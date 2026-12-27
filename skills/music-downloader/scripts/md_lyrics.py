"""md_lyrics.py — 五平台歌词（LRC）拉取与处理（纯标准库）

覆盖 netease / qq / kugou / kuwo / yinyueku 五个平台的歌词接口，纯 Python 实现。

对外入口：
    fetch(source, songid, name="", artist="", duration=0, mode="both") -> str
        mode: "both"（默认，译文行紧跟在原文行后）/ "orig"（只要原文）/ "trans"（只要译文）

各源形态：
    netease  POST weapi/song/lyric（lrc.lyric + 独立 tlyric，按时间戳并，输出 BOM + CRLF）
    qq       GET c.y.qq.com lyric fcg（lyric/trans 是 base64 的 LRC，需 Referer）
    kugou    GET krcs.kugou.com/search → lyrics.kugou.com/download（content 是 base64）
    kuwo     GET newlyric.kuwo.cn/newlyric.lrc?<XOR("yeelion")+base64>（响应 = 头 + zlib(gb18030)）
    yinyueku POST api.php types=lyric（lyric + tlyric，同网易口径）
"""

import base64
import json
import os
import re
import zlib

import md_http as http

BOM = "\ufeff"
KUGOU_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36"
)
KUWO_LYRIC_KEY = "yeelion"
KUWO_LYRIC_URL = "http://newlyric.kuwo.cn/newlyric.lrc?"
KUWO_LYRIC_REFERER = "http://www.kuwo.cn/"
KUWO_LYRIC_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36"
)


# ============================================================
# 时间戳 / 合并 / 模式过滤（离线可测）
# ============================================================


def _split_lines(text: str):
    """按 \n 切行（兼容 \r\n；不做行尾清洗）。"""
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def tagof(line: str) -> str:
    """取行首时间戳标签（含方括号），如 `[00:12.345]`；元信息行/非法形状返回 ""。"""
    s = line.lstrip(" \t")
    if not s.startswith("["):
        return ""
    j = s.find("]")
    if j < 0:
        return ""
    tag = s[:j + 1]
    inner = tag[1:-1]
    if ":" not in inner or len(inner) < 4:
        return ""
    for c in inner:
        if c not in ":." and not ("0" <= c <= "9"):
            return ""
    return tag


def aftertag(line: str, tag: str) -> str:
    """去掉标签及其之前的内容，返回后面的文本（找不到返回 ""）。"""
    idx = line.find(tag)
    if idx < 0:
        return ""
    return line[idx + len(tag):]


def to_crlf(text: str) -> str:
    """重排为 CRLF（跳过空行；末尾正好一个 CRLF）。"""
    out = []
    for ln in _split_lines(text):
        if ln == "":
            continue
        out.append(ln + "\r\n")
    return "".join(out)


def merge_translation(lrc: str, tlyric: str) -> str:
    """把译文按时间戳并进原文（同一时间戳 ⇒ 译文紧跟在原文行后面），输出 CRLF。

    tlyric 为空 / 解不出任何有效译文行 ⇒ 原文原样返回（不改行尾）。
    """
    if tlyric == "":
        return lrc
    trans = {}
    for t in _split_lines(tlyric):
        tag = tagof(t)
        if tag == "":
            continue
        text = aftertag(t, tag)
        if text == "":
            continue
        trans[tag] = text
    if not trans:
        return lrc
    out = []
    for ln in _split_lines(lrc):
        if ln == "":
            continue
        out.append(ln + "\r\n")
        tag = tagof(ln)
        if tag != "" and tag in trans:
            out.append(tag + trans[tag] + "\r\n")
    return "".join(out)


def compose_lrc(lrc: str, tlyric: str, mode: str = "both") -> str:
    """按模式合成：both（合并）/ orig（原文）/ trans（译文，无译文退回原文）。"""
    if lrc == "":
        return ""
    lrc = lrc.replace("\r\n", "\n")
    if mode == "orig":
        return to_crlf(lrc)
    tly = (tlyric or "").replace("\r\n", "\n")
    if tly == "":
        return to_crlf(lrc)
    if mode == "trans":
        return to_crlf(tly)
    return merge_translation(lrc, tly)


def filter_interleaved(text: str, mode: str = "both") -> str:
    """行内混排译文的 LRC（酷我）：同一时间戳连续出现两行时，后一行视为译文。

    mode == "both" 原样返回；"orig" 丢译文行；"trans" 只留译文行（一条都没有则退回原文）。
    """
    if mode not in ("orig", "trans") or text == "":
        return text
    raw = [ln for ln in _split_lines(text) if ln != ""]
    tags = [tagof(ln) for ln in raw]
    # 同一时间戳连续两行时，后一行才是译文（前一行是原文）
    is_tr = [
        (tags[i] != "" and i > 0 and tags[i - 1] == tags[i])
        for i in range(len(raw))
    ]
    if mode == "orig":
        keep = [ln for ln, tr in zip(raw, is_tr) if not tr]
    else:
        keep = [ln for ln, tr in zip(raw, is_tr) if tr]
        if not keep:
            keep = raw
    return "".join(ln + "\r\n" for ln in keep)


# ============================================================
# 网易云
# ============================================================


def fetch_netease(songid: str, mode: str = "both") -> str:
    import md_providers as P

    if not songid:
        return ""
    payload = {"id": str(songid), "lv": "-1", "kv": "-1", "tv": "-1", "csrf_token": ""}
    root = P._netease_post("/weapi/song/lyric?csrf_token=", payload)
    if not isinstance(root, dict) or root.get("code") != 200:
        return ""
    lrc = str((root.get("lrc") or {}).get("lyric", "") or "")
    tly = str((root.get("tlyric") or {}).get("lyric", "") or "")
    if not lrc:
        return ""
    return BOM + compose_lrc(lrc, tly, mode)


# ============================================================
# QQ 音乐
# ============================================================


def fetch_qq(songid: str, mode: str = "both") -> str:
    mid = songid.split("#", 1)[0]
    if not mid:
        return ""
    url = (
        "https://c.y.qq.com/lyric/fcgi-bin/fcg_query_lyric_new.fcg?songmid="
        + mid
        + "&format=json&g_tk=5381&loginUin=0&hostUin=0&inCharset=utf8&outCharset=utf-8"
        + "&notice=0&platform=yqq&needNewCode=0"
    )
    headers = {"Referer": "https://y.qq.com/portal/player.html"}
    try:
        status, _h, raw = http.request("GET", url, headers=headers, timeout=20)
    except Exception:  # noqa: BLE001
        return ""
    if status != 200:
        return ""
    try:
        root = json.loads(raw.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        return ""
    if not isinstance(root, dict):
        return ""
    rc = root.get("retcode", -1)
    if rc is None:
        rc = -1
    if int(rc) != 0:
        return ""
    b64 = str(root.get("lyric", "") or "")
    if not b64:
        return ""
    try:
        lrc = base64.b64decode(b64).decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return ""
    tly = ""
    tb64 = str(root.get("trans", "") or "")
    if tb64 and mode != "orig":
        try:
            tly = base64.b64decode(tb64).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            tly = ""
    lrc = lrc.replace("\r\n", "\n")
    if lrc == "":
        return ""
    if lrc.startswith(BOM):
        body = lrc[1:]
    else:
        body = lrc
    text = compose_lrc(body, tly, mode) if tly else to_crlf(body)
    return BOM + text


# ============================================================
# 酷狗
# ============================================================


def fetch_kugou(audio_hash: str, name: str = "", artist: str = "", duration: int = 0, mode: str = "both") -> str:
    if not audio_hash:
        return ""
    params = {"ver": "1", "man": "yes", "client": "mobi", "hash": audio_hash}
    if name:
        params["keyword"] = name + (" - " + artist if artist else "")
    if duration and int(duration) > 0:
        params["duration"] = str(int(duration))
    try:
        status, _h, raw = http.request(
            "GET", "https://krcs.kugou.com/search?" + http.encode_query(params),
            headers={"User-Agent": KUGOU_UA}, timeout=20,
        )
    except Exception:  # noqa: BLE001
        return ""
    if status != 200:
        return ""
    try:
        j1 = json.loads(raw.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        return ""
    cands = j1.get("candidates") if isinstance(j1, dict) else None
    if not isinstance(cands, list) or not cands:
        return ""
    c = cands[0] if isinstance(cands[0], dict) else {}
    lid = str(c.get("id", "") or "")
    akey = str(c.get("accesskey", "") or "")
    if not lid or not akey:
        return ""
    q = http.encode_query({"ver": "1", "client": "pc", "id": lid, "accesskey": akey, "fmt": "lrc", "charset": "utf8"})
    try:
        status, _h, raw = http.request(
            "GET", "https://lyrics.kugou.com/download?" + q,
            headers={"User-Agent": KUGOU_UA}, timeout=20,
        )
    except Exception:  # noqa: BLE001
        return ""
    if status != 200:
        return ""
    try:
        j2 = json.loads(raw.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        return ""
    if not isinstance(j2, dict) or int(j2.get("status", -1) or -1) != 200:
        return ""
    b64 = str(j2.get("content", "") or "")
    if not b64:
        return ""
    try:
        lrc = base64.b64decode(b64).decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return ""
    if len(lrc) <= 16:  # 空内容 / 占位词（"无歌词"）
        return ""
    if mode in ("orig", "trans"):
        return filter_interleaved(lrc, mode)
    return lrc


# ============================================================
# 酷我
# ============================================================


def kuwo_lyric_params(songid: str) -> str:
    """base64( 逐字节异或("user=...&rid=MUSIC_<rid>", "yeelion") )，'+' 转义成 %2B。"""
    plain = "user=12345,web,web,web&requester=localhost&req=1&rid=MUSIC_" + str(songid)
    key = KUWO_LYRIC_KEY.encode("utf-8")
    data = plain.encode("utf-8")
    mixed = bytes(b ^ key[i % len(key)] for i, b in enumerate(data))
    return base64.b64encode(mixed).decode("ascii").replace("+", "%2B")


def decode_kuwo_lyric_body(raw: bytes) -> str:
    """响应 = "tp=content\\r\\n...\\r\\n\\r\\n" + zlib(gb18030 LRC)。"""
    if raw is None or len(raw) < 16:
        return ""
    if not raw.startswith(b"tp=content"):
        return ""
    idx = raw.find(b"\r\n\r\n")
    skip = 4
    if idx < 0:
        idx = raw.find(b"\n\n")
        skip = 2
    if idx < 0:
        return ""
    start = idx + skip
    if start + 2 >= len(raw):
        return ""
    zbody = raw[start:]
    if (zbody[0] & 0x0F) != 8:
        return ""
    try:
        obj = zlib.decompressobj()
        data = obj.decompress(zbody) + obj.flush()
    except Exception:  # noqa: BLE001
        try:
            data = zlib.decompressobj(-15).decompress(zbody[2:])
        except Exception:  # noqa: BLE001
            return ""
    return data.decode("gb18030", "replace")


def fetch_kuwo(songid: str, mode: str = "both") -> str:
    if not songid:
        return ""
    url = KUWO_LYRIC_URL + kuwo_lyric_params(songid)
    try:
        status, _h, raw = http.request(
            "GET", url, headers={"User-Agent": KUWO_LYRIC_UA, "Referer": KUWO_LYRIC_REFERER}, timeout=15
        )
    except Exception:  # noqa: BLE001
        return ""
    if status != 200:
        return ""
    text = decode_kuwo_lyric_body(raw)
    if text == "":
        return ""
    if mode in ("orig", "trans"):
        return filter_interleaved(text, mode)
    return text


# ============================================================
# 音乐库（yinyueku.cn）
# ============================================================


def fetch_yinyueku(songid: str, mode: str = "both") -> str:
    import md_providers as P

    usrc, sid, sign, lyricid, _pic = P._yinyueku_parse_id(songid)
    if lyricid == "":
        lyricid = sid
    if usrc == "" or lyricid == "":
        return ""
    root = P._yinyueku_post({"types": "lyric", "id": lyricid, "source": usrc, "song": sid, "sign": sign})
    if not isinstance(root, dict):
        return ""
    lrc = str(root.get("lyric", "") or "")
    tly = str(root.get("tlyric", "") or "")
    if not lrc:
        return ""
    return BOM + compose_lrc(lrc, tly, mode)


# ============================================================
# 统一入口
# ============================================================


def fetch(source: str, songid: str, name: str = "", artist: str = "", duration: int = 0, mode: str = "both") -> str:
    """按音源取歌词文本（已按 mode 合成；失败/无歌词返回 ""）。"""
    try:
        if source == "netease":
            return fetch_netease(songid, mode)
        if source == "qq":
            return fetch_qq(songid, mode)
        if source == "kugou":
            return fetch_kugou(songid, name, artist, duration, mode)
        if source == "kuwo":
            return fetch_kuwo(songid, mode)
        if source == "yinyueku":
            return fetch_yinyueku(songid, mode)
    except Exception:  # noqa: BLE001
        return ""
    return ""


def save(text: str, path: str) -> int:
    """写 .lrc（UTF-8，不做换行转换）。返回写入字节数；text 为空返回 0。父目录不存在会自动创建。"""
    if not text:
        return 0
    path = os.path.expanduser(path)
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    data = text.encode("utf-8")
    with open(path, "wb") as f:
        f.write(data)
    return len(data)
