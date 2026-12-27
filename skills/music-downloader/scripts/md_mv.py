"""md_mv.py — 三平台 MV（音乐视频）搜索 / 取直链：netease / qq / kugou

MV 接口为本 skill 独立实现（2026-12-27 实测）：
  netease  POST /weapi/search/get {"type":"1004"} → result.mvs[]
            GET  /api/song/enhance/play/mv/url?id=<mvid>&r=<1080|720|480|240>
  qq       GET  c.y.qq.com/soso/fcgi-bin/client_search_cp?t=12 → data.mv.list[]（vid = v_id）
            POST u.y.qq.com/cgi-bin/musicu.fcg  module=music.stream.MvUrlProxy method=GetMvUrls
                 → data[vid].mp4[]（code==0 的条目取 freeflow_url[0]；format 264=H.264 / 265=H.265）
  kugou    GET  mobilecdn.kugou.com/api/v3/search/mv → data.info[]（hash）
            GET  trackermv.kugou.com/interface/index?cmd=100&hash=<H>&key=md5(H+"kugoumvcloud")&ext=mp4
                 → mvdata.{rq,sq,hd,sd}.downurl；兜底 cmd=4 → mkv（key=md5(H+"kgcloud")）

视频直链都有时效（网易 expi=3600s；酷狗/QQ 带日期或 vkey）⇒ 一律现取现下，下载失败重新 resolve 再续传。
"""

import json
from dataclasses import dataclass, field
from typing import List, Optional

import md_crypto as mc
import md_http as http
import md_providers as P

MV_SOURCES = ["netease", "qq", "kugou"]


@dataclass
class Mv:
    source: str
    id: str
    title: str = ""
    artist: str = ""
    duration: int = 0
    cover: str = ""
    extra: dict = field(default_factory=dict)

    # 让 musicdl.rank_score 能像 Song 一样打分（name / artist / album / size）
    @property
    def name(self) -> str:
        return self.title

    @property
    def album(self) -> str:
        return ""

    @property
    def size(self) -> int:
        return 0

    def display(self) -> str:
        dur = "%d:%02d" % (self.duration // 60, self.duration % 60) if self.duration else "-:-"
        parts = [self.title or "(无标题)"]
        if self.artist:
            parts.append("- " + self.artist)
        return " ".join(parts) + "  [%s]" % dur


def _ext_from_url(link: str) -> str:
    low = link.lower()
    if "?" in low:
        low = low.split("?", 1)[0]
    for e in ("mp4", "mkv", "flv", "mov", "webm"):
        if low.endswith("." + e):
            return e
    return ""


def _json_get(url: str, headers: dict = None, timeout: int = 20):
    try:
        status, _h, body = http.request("GET", url, headers=headers, timeout=timeout)
        if status != 200:
            return None
        return json.loads(body.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        return None


def tier_order(quality: str, tiers: List[str]) -> List[str]:
    """把 --quality（best/1080/720/480）映射成从高到低的取值顺序（tiers 已按高→低）。"""
    if quality not in ("1080", "720", "480"):
        return list(tiers)
    want = {"1080": 0, "720": 1, "480": 2}[quality]
    want = min(want, len(tiers) - 1)
    return list(tiers[want:])


# ============================================================
# 网易云
# ============================================================


def search_netease(keyword: str, limit: int = 5) -> List[Mv]:
    root = P._netease_post("/weapi/search/get?csrf_token=", {"s": keyword, "type": "1004", "limit": str(limit), "offset": "0"})
    out: List[Mv] = []
    if not isinstance(root, dict) or root.get("code") != 200:
        return out
    mvs = (root.get("result") or {}).get("mvs")
    if not isinstance(mvs, list):
        return out
    for m in mvs:
        if not isinstance(m, dict):
            continue
        mid = str(m.get("id", "") or "")
        if not mid:
            continue
        out.append(Mv(
            "netease", mid, str(m.get("name", "") or ""), str(m.get("artistName", "") or ""),
            int(m.get("duration", 0) or 0) // 1000, str(m.get("cover", "") or ""),
            {"play_count": int(m.get("playCount", 0) or 0)},
        ))
    return out


NETEASE_MV_TIERS = ["1080", "720", "480", "240"]


def _netease_mv_url_once(mvid: str, r: str) -> Optional[P.Resolved]:
    api = "https://music.163.com/api/song/enhance/play/mv/url?id=%s&r=%s" % (mvid, r)
    root = _json_get(api, headers={"Referer": "https://music.163.com/"}, timeout=20)
    if not isinstance(root, dict) or root.get("code") != 200:
        return None
    d = root.get("data") or {}
    if not isinstance(d, dict):
        return None
    link = str(d.get("url", "") or "")
    if not link.startswith("http"):
        return None
    ext = _ext_from_url(link) or "mp4"
    return P.Resolved(link, ext, int(d.get("size", 0) or 0),
                      "官方 r=%s（签名 %ss 过期）" % (r, int(d.get("expi", 0) or 0)))


def resolve_netease(mv: Mv, quality: str = "best") -> Optional[P.Resolved]:
    for r in tier_order(quality, NETEASE_MV_TIERS):
        got = _netease_mv_url_once(mv.id, r)
        if got:
            return got
    return None


# ============================================================
# QQ 音乐
# ============================================================


def search_qq(keyword: str, limit: int = 5) -> List[Mv]:
    params = {
        "p": "1", "n": str(limit), "w": keyword, "format": "json", "cr": "1", "new_json": "1", "t": "12",
    }
    api = "https://c.y.qq.com/soso/fcgi-bin/client_search_cp?" + http.encode_query(params)
    root = _json_get(api, headers={"Referer": "https://y.qq.com/"}, timeout=20)
    out: List[Mv] = []
    if not isinstance(root, dict) or root.get("code") != 0:
        return out
    lst = (((root.get("data") or {}).get("mv") or {}).get("list")) or []
    if not isinstance(lst, list):
        return out
    for it in lst:
        if not isinstance(it, dict):
            continue
        vid = str(it.get("v_id", "") or "")
        if not vid:
            continue
        # singer_name 可能是字符串或列表
        artist = ""
        sn = it.get("singer_name")
        if isinstance(sn, list):
            artist = "/".join(str(x.get("name", x) if isinstance(x, dict) else x) for x in sn)
        elif isinstance(sn, str):
            artist = sn
        out.append(Mv(
            "qq", vid, str(it.get("mv_name", "") or ""), artist.strip(),
            int(it.get("duration", 0) or 0), str(it.get("mv_pic_url", "") or ""),
            {"mv_id": it.get("mv_id"), "pay": int(it.get("pay", 0) or 0), "notplay": int(it.get("notplay", 0) or 0)},
        ))
    return out


def _qq_mv_tiers(vid: str, codec: str = "264") -> List[tuple]:
    """返回按体积升序的 [(file_size, url, raw_entry)]；失败返回 []。"""
    param = {
        "vids": [vid], "request_type": 10003, "guid": P.QQ_GUID, "videoformat": 1,
        "format": int(codec), "dolby": 1, "use_new_domain": 1, "use_ipv6": 1,
    }
    key = "music.stream.MvUrlProxy.GetMvUrls"
    body = {
        "comm": P._qq_comm("24", with_qimei=False),
        key: {"module": "music.stream.MvUrlProxy", "method": "GetMvUrls", "param": param},
    }
    for attempt in range(2):
        try:
            status, _h, raw = http.request(
                "POST", P.QQ_API, headers=P.QQ_HEADERS,
                data=json.dumps(body, separators=(",", ":")).encode("utf-8"), timeout=20,
            )
            if status != 200:
                continue
            root = json.loads(raw.decode("utf-8", "replace"))
            mod = root.get(key) if isinstance(root, dict) else None
            data = (mod or {}).get("data") if isinstance(mod, dict) else None
            d = data.get(vid) if isinstance(data, dict) else None
            if not isinstance(d, dict):
                continue
            tiers = []
            for f in d.get("mp4") or []:
                if not isinstance(f, dict) or int(f.get("code", -1) or 0) != 0:
                    continue
                urls = f.get("freeflow_url") or []
                link = ""
                for u in urls:
                    if isinstance(u, str) and u.startswith("http"):
                        link = u
                        break
                if not link:
                    continue
                tiers.append((int(f.get("fileSize", 0) or 0), link, f))
            tiers.sort(key=lambda x: x[0])
            if tiers:
                return tiers
        except Exception:  # noqa: BLE001
            pass
    return []


def qq_tier_index(quality: str, n: int) -> int:
    """QQ 的 mp4 档位按体积升序（实测 3 档 = 360P / 480P / 720P；1080P 档 code!=0 需登录）。

    best / 1080 / 720 → 最大档（未登录最高通常 720P）；480 → 中间档（<3 档时取最小档）。
    """
    if n <= 1:
        return 0
    if quality == "480":
        return 1 if n >= 3 else 0
    return n - 1  # best / 1080 / 720


def resolve_qq(mv: Mv, quality: str = "best", codec: str = "264") -> Optional[P.Resolved]:
    tiers = _qq_mv_tiers(mv.id, codec)
    if not tiers:
        return None
    idx = qq_tier_index(quality, len(tiers))
    size, link, entry = tiers[idx]
    ext = _ext_from_url(link) or "mp4"
    label = ("低档/最小", "中档", "高档/最大")[min(idx, 2)]
    return P.Resolved(link, ext, size, "官方 GetMvUrls[format=%s, %s, 共%d档]" % (codec, label, len(tiers)))


# ============================================================
# 酷狗
# ============================================================

KUGOU_MV_SEARCH_API = "https://mobilecdn.kugou.com/api/v3/search/mv?"
KUGOU_MV_TRACKER = "https://trackermv.kugou.com/interface/index"
KUGOU_MV_TIERS = ["rq", "sq", "hd", "sd"]  # 体积从大到小：原画/超清/高清/标清
# 实测分辨率（《稻香》MV，ffprobe）：sd=768x432 / hd=960x540 / sq=1280x720 / rq=1920x1080
KUGOU_TIER_NAMES = {"rq": "原画", "sq": "超清", "hd": "高清", "sd": "标清"}
# --quality → 酷狗档位尝试顺序（从高到低；rq=1080P、sq=720P、hd=540P、sd=480P）
KUGOU_Q_ORDER = {
    "best": ["rq", "sq", "hd", "sd"],
    "1080": ["rq", "sq", "hd", "sd"],
    "720": ["sq", "hd", "sd"],
    "480": ["sd"],
}


def kugou_mv_key(audio_hash: str) -> str:
    """key = md5(hash + 'kugoumvcloud')（注意：不是音频的 'kgcloudv2'）。"""
    return mc.md5_hex(audio_hash.upper() + "kugoumvcloud")


def search_kugou(keyword: str, limit: int = 5) -> List[Mv]:
    q = http.encode_query({"format": "json", "keyword": keyword, "page": "1", "pagesize": str(limit)})
    root = _json_get(KUGOU_MV_SEARCH_API + q, timeout=20)
    out: List[Mv] = []
    if not isinstance(root, dict):
        return out
    info = ((root.get("data") or {}).get("info")) or []
    if not isinstance(info, list):
        return out
    for s in info:
        if not isinstance(s, dict):
            continue
        h = str(s.get("hash", "") or "")
        if not h:
            continue
        cover = str(s.get("imgurl", "") or "").replace("{size}", "480")
        out.append(Mv(
            "kugou", h, str(s.get("filename", "") or ""), str(s.get("singername", "") or ""),
            int(s.get("duration", 0) or 0), cover,
        ))
    return out


def _kugou_mvdata(audio_hash: str):
    h = audio_hash.upper()
    api = KUGOU_MV_TRACKER + "?" + http.encode_query({"cmd": "100", "hash": h, "key": kugou_mv_key(h), "ext": "mp4"})
    for attempt in range(2):  # 偶发空响应/网络抖动：重试一次，避免直接掉到 mkv 兜底
        root = _json_get(api, timeout=20)
        md = root.get("mvdata") if isinstance(root, dict) else None
        if isinstance(md, dict) and md:
            return md
    return {}


def _kugou_mv_mkv(audio_hash: str) -> Optional[P.Resolved]:
    """兜底 cmd=4：单条 mkv（key=md5(H+'kgcloud')）。"""
    h = audio_hash.upper()
    api = KUGOU_MV_TRACKER + "?" + http.encode_query({"cmd": "4", "hash": h, "key": mc.md5_hex(h + "kgcloud"), "ext": "mp4"})
    root = _json_get(api, timeout=20)
    if not isinstance(root, dict):
        return None
    link = str(root.get("url", "") or "")
    if not link.startswith("http"):
        return None
    ext = _ext_from_url(link) or "mkv"
    return P.Resolved(link, ext, int(root.get("fileSize", 0) or 0), "兜底 cmd=4[mkv]")


def resolve_kugou(mv: Mv, quality: str = "best") -> Optional[P.Resolved]:
    md = _kugou_mvdata(mv.id)
    for t in KUGOU_Q_ORDER.get(quality, KUGOU_Q_ORDER["best"]):
        v = md.get(t)
        if not isinstance(v, dict):
            continue
        link = str(v.get("downurl", "") or "")
        if not link.startswith("http"):
            continue
        ext = _ext_from_url(link) or "mp4"
        return P.Resolved(link, ext, int(v.get("filesize", 0) or 0),
                          "官方 cmd=100[%s/%s]" % (t, KUGOU_TIER_NAMES.get(t, t)))
    return _kugou_mv_mkv(mv.id)


# ============================================================
# 统一入口
# ============================================================

_SEARCHERS = {"netease": search_netease, "qq": search_qq, "kugou": search_kugou}
_RESOLVERS = {"netease": resolve_netease, "qq": resolve_qq, "kugou": resolve_kugou}


def search(source: str, keyword: str, limit: int = 5) -> List[Mv]:
    fn = _SEARCHERS.get(source)
    if fn is None:
        raise ValueError("unknown MV source: " + source)
    for attempt in range(2):
        try:
            rows = fn(keyword, limit)
        except Exception:  # noqa: BLE001
            rows = []
        if rows or attempt == 1:
            return rows
    return []


def resolve(mv: Mv, quality: str = "best") -> Optional[P.Resolved]:
    fn = _RESOLVERS.get(mv.source)
    if fn is None:
        return None
    try:
        return fn(mv, quality)
    except Exception:  # noqa: BLE001
        return None


def verify_video(path: str) -> bool:
    """下完验魔数：mp4/mov（offset 4 = 'ftyp'）、mkv/webm（1A 45 DF A3）、flv。"""
    try:
        with open(path, "rb") as f:
            head = f.read(16)
    except Exception:  # noqa: BLE001
        return False
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return True
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return True
    if head[:3] == b"FLV":
        return True
    return False
