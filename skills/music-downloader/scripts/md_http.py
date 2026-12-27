"""md_http.py — 极简 HTTP 客户端（urllib，关闭 SSL 校验，支持重定向控制 / gzip / Range / 续传下载）"""

import json
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36"
)

_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False
_SSL_CTX.verify_mode = ssl.CERT_NONE

DEFAULT_TIMEOUT = 20


class HttpError(Exception):
    def __init__(self, msg, status=None):
        super().__init__(msg)
        self.status = status


def encode_query(params: dict) -> str:
    """dict -> urlencoded query string（不带前导 ?）"""
    return urllib.parse.urlencode(params, quote_via=urllib.parse.quote)


def request(
    method: str,
    url: str,
    headers: dict = None,
    data: bytes = None,
    timeout: int = DEFAULT_TIMEOUT,
    follow_redirects: bool = True,
    max_bytes: int = None,
    ssl_context=None,
):
    """发一次 HTTP 请求，返回 (status, headers(lower-case dict), body_bytes)。

    - 不做自动重定向（除非 follow_redirects=True），这样能读到 302 的 Location；
    - 任何网络错误都抛 HttpError（调用方用 try 兜住）。
    """
    hdrs = {"User-Agent": UA, "Accept-Encoding": "identity"}
    if headers:
        hdrs.update({k: v for k, v in headers.items() if v is not None})
    ctx = ssl_context if ssl_context is not None else _SSL_CTX
    cur_url = url
    cur_method = method.upper()
    cur_data = data
    for _hop in range(6):
        try:
            req = urllib.request.Request(cur_url, data=cur_data, method=cur_method, headers=hdrs)
            resp = urllib.request.urlopen(req, timeout=timeout, context=ctx)
        except urllib.error.HTTPError as e:
            status = e.code
            resp_headers = {k.lower(): v for k, v in (e.headers or {}).items()}
            body = b""
            try:
                body = e.read() if max_bytes is None else e.read(max_bytes)
            except Exception:
                pass
            if status in (301, 302, 303, 307, 308) and follow_redirects and "location" in resp_headers:
                cur_url = urllib.parse.urljoin(cur_url, resp_headers["location"])
                if status == 303:
                    cur_method, cur_data = "GET", None
                continue
            return status, resp_headers, body
        except Exception as e:  # noqa: BLE001
            raise HttpError("%s %s: %s" % (method, url, e)) from e
        with resp:
            status = resp.getcode()
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            body = resp.read() if max_bytes is None else resp.read(max_bytes)
            if resp_headers.get("content-encoding", "").lower() == "gzip":
                import gzip

                try:
                    body = gzip.decompress(body)
                except Exception:
                    pass
        if status in (301, 302, 303, 307, 308) and "location" in resp_headers:
            if not follow_redirects:
                return status, resp_headers, body
            cur_url = urllib.parse.urljoin(cur_url, resp_headers["location"])
            if status == 303:
                cur_method, cur_data = "GET", None
            continue
        return status, resp_headers, body
    raise HttpError("too many redirects: " + url)


def get_text(url: str, headers: dict = None, timeout: int = DEFAULT_TIMEOUT) -> str:
    status, _h, body = request("GET", url, headers=headers, timeout=timeout)
    return body.decode("utf-8", "replace")


def get_json(url: str, headers: dict = None, timeout: int = DEFAULT_TIMEOUT):
    return json.loads(get_text(url, headers=headers, timeout=timeout))


def post_json(url: str, payload, headers: dict = None, timeout: int = DEFAULT_TIMEOUT):
    """payload 可以是 dict（默认 JSON 体）、str 或 bytes。"""
    if isinstance(payload, (dict, list)):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        h = {"Content-Type": "application/json"}
        if headers:
            h.update(headers)
        headers = h
    elif isinstance(payload, str):
        body = payload.encode("utf-8")
    else:
        body = payload
    status, _h, raw = request("POST", url, headers=headers, data=body, timeout=timeout)
    return json.loads(raw.decode("utf-8", "replace"))


def probe_audio(link: str, headers: dict = None, timeout: int = DEFAULT_TIMEOUT):
    """Range 0-63 探一下：返回 (ok, total_bytes, head_bytes)。"""
    if not link or not str(link).startswith("http"):
        return False, -1, b""
    h = {"Range": "bytes=0-63"}
    if headers:
        h.update(headers)
    try:
        status, hdrs, body = request("GET", link, headers=h, timeout=timeout, max_bytes=64)
    except HttpError:
        return False, -1, b""
    if status not in (200, 206):
        return False, -1, body[:16]
    total = -1
    cr = hdrs.get("content-range", "")
    if "/" in cr:
        tail = cr.split("/", 1)[1].strip()
        if tail.isdigit():
            total = int(tail)
    elif status == 200:
        cl = hdrs.get("content-length", "")
        if cl.isdigit():
            total = int(cl)
        total = max(total, len(body)) if total >= 0 else len(body)
    return True, total, body[:64]


def range_total(value: str) -> int:
    """解析 Content-Range 的总长：'bytes 0-63/55397039' 或 'bytes */55397039' → int；拿不到返回 -1。"""
    if not value or "/" not in value:
        return -1
    tail = value.rsplit("/", 1)[1].strip()
    return int(tail) if tail.isdigit() else -1


def _open_download(url: str, hdrs: dict, pos: int, timeout: int):
    h = dict(hdrs)
    if pos > 0:
        h["Range"] = "bytes=%d-" % pos
    req = urllib.request.Request(url, headers=h)
    return urllib.request.urlopen(req, timeout=timeout, context=_SSL_CTX)


def download(url: str, dest: str, headers: dict = None, timeout: int = 60, expected: int = 0) -> int:
    """下载直链到 dest（支持断点续传）。返回落盘后的总字节数。

    续传策略（避免把异源同名文件续成坏文件）：
      - 下载过程写 `<dest>.part`，**成功后**才 os.replace 成正式文件；正式文件永远不会是残缺的；
      - 重跑时若 `.part` 存在 → 带 Range 续传；expected（调用方已知的目标字节数）对不上就丢弃重下；
      - 416 看 Content-Range 的 total：等于 .part 大小才算已下完并落盘，否则从头下；
      - 206 返回的 total 与 expected 不符 ⇒ 关流重下。
    """
    base_hdrs = {"User-Agent": UA}
    if headers:
        base_hdrs.update(headers)
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    part = dest + ".part"
    pos = os.path.getsize(part) if os.path.exists(part) else 0
    if expected > 0 and pos > expected:
        pos = 0  # .part 比目标还大 ⇒ 不是这一份，丢弃续传

    resp = None
    status = 0
    for _attempt in range(2):
        try:
            resp = _open_download(url, base_hdrs, pos, timeout)
        except urllib.error.HTTPError as e:
            if e.code == 416 and pos > 0:
                total = range_total(e.headers.get("Content-Range", "") if e.headers else "")
                if total == pos or (total < 0 and (expected <= 0 or pos == expected)):
                    os.replace(part, dest)  # .part 其实已完整
                    return pos
                pos = 0  # .part 与当前直链不匹配 ⇒ 从头下
                continue
            raise HttpError("download %s: HTTP %s" % (url, e.code), e.code) from e
        except Exception as e:  # noqa: BLE001
            raise HttpError("download %s: %s" % (url, e)) from e
        status = resp.getcode()
        if pos > 0 and status == 206:
            total = range_total(resp.headers.get("Content-Range", "") or "")
            if expected > 0 and total > 0 and total != expected:
                try:
                    resp.close()
                except Exception:  # noqa: BLE001
                    pass
                resp = None
                pos = 0  # 续传大小与目标不符 ⇒ 关流重下
                continue
        break
    if resp is None:
        raise HttpError("download %s: 无法建立下载流" % url)

    try:
        with resp:
            mode = "ab" if (pos > 0 and status == 206) else "wb"
            if mode == "wb":
                pos = 0
            with open(part, mode) as f:
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    pos += len(chunk)
    except Exception as e:  # noqa: BLE001
        raise HttpError("download %s: 中断于 %d 字节（.part 保留可续传）: %s" % (url, pos, e)) from e
    if expected > 0 and pos != expected:
        raise HttpError("download %s: 大小不符（得到 %d，期望 %d）" % (url, pos, expected))
    os.replace(part, dest)
    return pos


def head_size(url: str, headers: dict = None, timeout: int = DEFAULT_TIMEOUT) -> int:
    """HEAD 探 Content-Length（不支持 HEAD 时退回 Range 探测）。拿不到返回 -1。"""
    if not url or not str(url).startswith("http"):
        return -1
    h = dict(headers or {})
    try:
        status, hdrs, _b = request("HEAD", url, headers=h, timeout=timeout, max_bytes=0)
        if status in (200, 206) and hdrs.get("content-length", "").isdigit():
            return int(hdrs["content-length"])
    except HttpError:
        pass
    ok, total, _head = probe_audio(url, headers=headers, timeout=timeout)
    return total if ok else -1
