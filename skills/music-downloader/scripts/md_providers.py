"""md_providers.py — 五个音源的搜索 / 取直链实现

涵盖 netease / qq / kugou / kuwo / yinyueku 五个音源及第三方无损兜底链路，纯 Python 实现。

每个音源两个入口：
  search_<src>(keyword, limit) -> List[Song]
  resolve_<src>(song, quality)  -> Optional[Resolved(url, ext, size, note)]
quality: "best"（优先无损，失败回落平台最高可用）/ "high"（优先平台 320k mp3）/ "any"
"""

import json
import random
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import List, Optional

import md_crypto as mc
import md_http as http

SOURCES = ["netease", "qq", "kugou", "kuwo", "yinyueku"]


@dataclass
class Song:
    source: str
    id: str
    name: str = ""
    artist: str = ""
    album: str = ""
    duration: int = 0
    ext: str = ""
    size: int = 0
    cover: str = ""
    extra: dict = field(default_factory=dict)

    def display(self) -> str:
        dur = "%d:%02d" % (self.duration // 60, self.duration % 60) if self.duration else "-:-"
        size = human_size(self.size) if self.size else ""
        parts = [self.name, "-", self.artist]
        if self.album:
            parts.append("《" + self.album + "》")
        tail = "  [%s]" % dur
        if self.ext or size:
            tail += "  " + self.ext + " " + size
        return " ".join(parts) + tail


@dataclass
class Resolved:
    url: str
    ext: str = ""
    size: int = 0
    note: str = ""


def human_size(n: int) -> str:
    if not n or n <= 0:
        return ""
    if n >= 1 << 30:
        return "%.2f GB" % (n / (1 << 30))
    if n >= 1 << 20:
        return "%.2f MB" % (n / (1 << 20))
    return "%d KB" % (n // 1024)


def _ext_from_url(link: str) -> str:
    low = link.lower()
    if "?" in low:
        low = low.split("?", 1)[0]
    for e in ("flac", "mp3", "m4a", "ogg", "wav", "ape"):
        if low.endswith("." + e):
            return e
    return ""


def _audio_head_ok(raw: bytes, want_flac: bool) -> bool:
    if len(raw) < 4:
        return False
    if raw[:4] == b"fLaC":
        return True
    if want_flac:
        return False
    if raw[:3] == b"ID3" or raw[:4] == b"OggS" or raw[:4] == b"RIFF":
        return True
    if len(raw) >= 8 and raw[4:8] == b"ftyp":
        return True
    if raw[0] == 0xFF and (raw[1] & 0xE0) == 0xE0:
        return True
    return False


_TRIAL_SIZES = (252992, 208879)
_MIN_AUDIO_BYTES = 131072


def _link_ok(link: str, want_flac: bool, headers: dict = None) -> bool:
    """酷我直链实测：Range 64 字节探总长 + 音频魔数；短提示音一律拒。"""
    if not link or not _ext_from_url(link):
        return False
    if want_flac and _ext_from_url(link) != "flac":
        return False
    ok, total, head = http.probe_audio(link, headers=headers)
    if not ok:
        return False
    if total > 0:
        if total < _MIN_AUDIO_BYTES or total in _TRIAL_SIZES:
            return False
    return _audio_head_ok(head, want_flac)


def _json_get(url: str, headers: dict = None, timeout: int = 15):
    try:
        status, _h, body = http.request("GET", url, headers=headers, timeout=timeout)
        if status != 200:
            return None
        return json.loads(body.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        return None


def _redirect_target(api: str, headers: dict = None) -> str:
    """只读 302 Location（或 JSON url），别把整首 flac 拉进内存。"""
    try:
        status, hdrs, body = http.request("GET", api, headers=headers, timeout=20, follow_redirects=False, max_bytes=4096)
    except Exception:  # noqa: BLE001
        return ""
    link = (hdrs.get("location") or "").strip()
    if not link:
        text = body.decode("utf-8", "replace").strip()
        if text.startswith("{"):
            try:
                obj = json.loads(text)
                if isinstance(obj, dict):
                    link = str(obj.get("url", "") or "").strip()
            except Exception:  # noqa: BLE001
                link = ""
    if not link.startswith("http") or link == api:
        return ""
    return link


# ============================================================
# 网易云
# ============================================================

NETEASE_BASE = "https://music.163.com"
NETEASE_HEADERS = {
    "Referer": "https://music.163.com/",
    "Content-Type": "application/x-www-form-urlencoded",
}
NETEASE_LEVELS = ["jymaster", "hires", "lossless", "exhigh", "standard"]
_wynoflac = False      # qinglvai 游客每日 3 首配额用尽（42903）后，本进程不再逐档重试
_qinglvai_dead = False  # qinglvai 整站不可用（连续返回非 JSON）后，本进程直接走兜底


def _netease_post(path: str, payload: dict):
    body = mc.netease_weapi_body(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    try:
        status, _h, raw = http.request(
            "POST", NETEASE_BASE + path, headers=NETEASE_HEADERS, data=body.encode("utf-8"), timeout=20
        )
    except Exception:  # noqa: BLE001
        return None
    if status != 200:
        return None
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        return None


def _netease_cover_with_size(pic: str, size: int = 500) -> str:
    if not pic:
        return ""
    base = pic.split("?", 1)[0]
    return "%s?param=%dy%d" % (base, size, size)


def _netease_batch_sizes(ids: List[str]) -> dict:
    out = {}
    if not ids:
        return out
    payload = {"ids": "[" + ",".join(ids) + "]", "level": "exhigh", "encodeType": "mp3"}
    root = _netease_post("/weapi/song/enhance/player/url/v1?csrf_token=", payload)
    if not root or not isinstance(root.get("data"), list):
        return out
    for d in root["data"]:
        if not isinstance(d, dict):
            continue
        sid = str(d.get("id", "0"))
        sz = int(d.get("size", 0) or 0)
        if sid != "0" and sz > 0:
            out[sid] = sz
    return out


def _netease_batch_covers(ids: List[str]) -> dict:
    out = {}
    if not ids:
        return out
    cj = "[" + ",".join('{"id":%s}' % i for i in ids) + "]"
    url = NETEASE_BASE + "/api/v3/song/detail?" + http.encode_query({"c": cj})
    root = _json_get(url)
    if not isinstance(root, dict) or not isinstance(root.get("songs"), list):
        return out
    for d in root["songs"]:
        if not isinstance(d, dict):
            continue
        sid = str(d.get("id", "0"))
        pic = ""
        al = d.get("al")
        if isinstance(al, dict):
            pic = str(al.get("picUrl", "") or "")
        if not pic:
            alb = d.get("album")
            if isinstance(alb, dict):
                pic = str(alb.get("picUrl", "") or "")
        if sid != "0" and pic:
            out[sid] = _netease_cover_with_size(pic, 500)
    return out


def search_netease(keyword: str, limit: int = 5) -> List[Song]:
    payload = {"s": keyword, "type": "1", "limit": str(limit), "offset": "0"}
    root = _netease_post("/weapi/search/get?csrf_token=", payload)
    out: List[Song] = []
    if not root or root.get("code") != 200:
        return out
    res = root.get("result") or {}
    songs = res.get("songs") if isinstance(res, dict) else None
    if not isinstance(songs, list):
        return out
    for s in songs:
        if not isinstance(s, dict):
            continue
        sid = str(s.get("id", "") or "")
        if not sid or sid == "0":
            continue
        ar = s.get("artists")
        if not isinstance(ar, list):
            ar = s.get("ar") if isinstance(s.get("ar"), list) else []
        artist = "/".join(str(a.get("name", "")) for a in ar if isinstance(a, dict))
        al = s.get("album")
        if not isinstance(al, dict):
            al = s.get("al") if isinstance(s.get("al"), dict) else {}
        album = str(al.get("name", "") or "")
        ms = int(s.get("duration", 0) or 0) or int(s.get("dt", 0) or 0)
        out.append(Song("netease", sid, str(s.get("name", "") or ""), artist, album, ms // 1000))
    if not out:
        return out
    ids = [x.id for x in out]
    sizes = _netease_batch_sizes(ids)
    covers = _netease_batch_covers(ids)
    for x in out:
        sz = sizes.get(x.id, 0)
        if sz > 0:
            x.ext = "mp3"
            x.size = sz
        x.cover = covers.get(x.id, "")
    return out


def _netease_official_url(songid: str, level: str = "exhigh") -> str:
    payload = {"ids": "[" + songid + "]", "level": level, "encodeType": "mp3"}
    for attempt in range(2):  # 官方接口偶发空响应：隔 0.5s 重试一次
        root = _netease_post("/weapi/song/enhance/player/url/v1?csrf_token=", payload)
        data = root.get("data") if isinstance(root, dict) else None
        if isinstance(data, list):
            for d in data:
                if isinstance(d, dict) and str(d.get("id", "")) == songid:
                    link = str(d.get("url", "") or "")
                    if link.startswith("http"):
                        return link
        if attempt == 0:
            time.sleep(0.5)
    return ""


def _netease_thirdparty(songid: str) -> Optional[Resolved]:
    """无损走第三方聚合（游客配额有限）：qinglvai 逐档 → haitangw mp3 兜底。"""
    global _wynoflac, _qinglvai_dead
    if not _wynoflac and not _qinglvai_dead:
        answered = False
        for lv in NETEASE_LEVELS:
            api = (
                "https://music.qinglvai.top/api/index.php?route=/music/url&id="
                + urllib.parse.quote(songid) + "&level=" + lv + "&use=play&source=netease"
            )
            root = _json_get(api, timeout=20)
            if not isinstance(root, dict):
                continue
            answered = True
            code = int(root.get("code", -1) or 0)
            if code == 42903:
                _wynoflac = True
                break
            if code != 0:
                continue
            data = root.get("data") or {}
            song = data.get("song") if isinstance(data, dict) else None
            link = str((song or {}).get("url", "") or "")
            if link.startswith("http"):
                ext = _ext_from_url(link) or ("flac" if lv in ("jymaster", "hires", "lossless") else "mp3")
                size = int((song or {}).get("size", 0) or 0) or http.head_size(link)
                return Resolved(link, ext, max(size, 0), "第三方 qinglvai[%s]" % lv)
        if not answered:
            _qinglvai_dead = True  # 5 档都没回 JSON ⇒ 本轮进程不再白打
    h = _json_get(
        "https://musicapi.haitangw.net/music/wy.php?id=" + urllib.parse.quote(songid) + "&level=jymaster&type=json",
        timeout=20,
    )
    if isinstance(h, dict):
        link = str((h.get("data") or {}).get("url", "") or "")
        if link.startswith("http"):
            ext = _ext_from_url(link) or "mp3"
            return Resolved(link, ext, max(http.head_size(link), 0), "第三方 haitangw")
    return None


def resolve_netease(song: Song, quality: str = "best") -> Optional[Resolved]:
    if quality == "best":
        got = _netease_thirdparty(song.id)
        if got:
            return got
    link = _netease_official_url(song.id, "exhigh")
    if link:
        return Resolved(link, "mp3", song.size if song.ext == "mp3" else 0, "官方 exhigh 320k mp3")
    return None


# ============================================================
# QQ 音乐
# ============================================================

QQ_API = "https://u.y.qq.com/cgi-bin/musicu.fcg"
QQ_HEADERS = {
    "Referer": "https://y.qq.com/",
    "Origin": "https://y.qq.com",
    "Content-Type": "application/json",
}
QQ_CV = "13020508"
QQ_UID = "3931641530"
QQ_GUID = "1000000000"
QQ_MOD_SEARCH = "music.search.SearchCgiService"
QQ_METH_SEARCH = "DoSearchForQQMusicMobile"
QQ_MOD_VKEY = "music.vkey.GetVkey"
QQ_METH_VKEY = "UrlGetVkey"
QQ_TIERS = [
    ("F000", "flac", "size_flac"),
    ("A000", "ape", "size_ape"),
    ("M800", "mp3", "size_320mp3"),
    ("O600", "ogg", "size_192ogg"),
    ("M500", "mp3", "size_128mp3"),
]
QQ_QUALITIES = [14, 13, 12, 11, 10, 9]  # 臻品母带 → HQ 逐级降

_qq36_cache = ""


def _qq_q36() -> str:
    """QIMEI36：注册一次并缓存；失败回落公开兜底值（会被短时限流 ⇒ 搜索侧带指数退避重试）。"""
    global _qq36_cache
    if _qq36_cache:
        return _qq36_cache
    q = ""
    try:
        hdrs, body = mc.qq_qimei_payload()
        status, _h, raw = http.request(
            "POST", mc.QQ_PROXY, headers=hdrs, data=body.encode("utf-8"), timeout=15
        )
        if status == 200:
            q = mc.qq_qimei_from_response(json.loads(raw.decode("utf-8", "replace")))
    except Exception:  # noqa: BLE001
        q = ""
    if not q:
        q = mc.QQ_FALLBACK_Q36
    _qq36_cache = q
    return q


def _qq_comm(ct: str, with_qimei: bool = True) -> dict:
    """搜索要带 QIMEI36（不带只回 2.2KB 空壳）；vkey 取链**不能**带（兜底值会被判 invalidq，不带反而正常）。"""
    comm = {
        "ct": int(ct),
        "cv": int(QQ_CV),
        "v": int(QQ_CV),
        "tmeAppID": "qqmusic",
        "format": "json",
        "inCharset": "-utf-8",
        "outCharset": "-utf-8",
        "uid": QQ_UID,
    }
    if with_qimei:
        comm["QIMEI36"] = _qq_q36()
    return comm


def _qq_post(module: str, method: str, param: dict, ct: str = "11", with_qimei: bool = True):
    body = {
        "comm": _qq_comm(ct, with_qimei),
        "%s.%s" % (module, method): {"module": module, "method": method, "param": param},
    }
    try:
        status, _h, raw = http.request(
            "POST", QQ_API, headers=QQ_HEADERS,
            data=json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), timeout=20,
        )
    except Exception:  # noqa: BLE001
        return None
    if status != 200:
        return None
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        return None


def _qq_parse_id(songid: str):
    """复合 id: <songmid>#<前缀>；没带 # 按 M500。"""
    if "#" in songid:
        mid, prefix = songid.split("#", 1)
        return mid, (prefix or "M500")
    return songid, "M500"


def _qq_cover(albummid: str) -> str:
    mid = (albummid or "").strip()
    if not mid:
        return ""
    return "https://y.gtimg.cn/music/photo_new/T002R500x500M000" + mid + ".jpg"


def _qq_search_once(keyword: str, limit: int) -> List[Song]:
    searchid = str(
        int(random.randint(1, 20)) * 18014398509481984
        + int(random.randint(0, 4194304)) * 4294967296
        + int(time.time()) % 86400
    )
    param = {
        "searchid": searchid,
        "query": keyword,
        "search_type": 0,
        "num_per_page": limit,
        "page_num": 1,
        "highlight": 1,
        "grp": 1,
    }
    root = _qq_post(QQ_MOD_SEARCH, QQ_METH_SEARCH, param, "11")
    out: List[Song] = []
    if not isinstance(root, dict):
        return out
    mod = root.get("%s.%s" % (QQ_MOD_SEARCH, QQ_METH_SEARCH))
    if not isinstance(mod, dict):
        return out
    data = mod.get("data") or {}
    body = data.get("body") if isinstance(data, dict) else None
    items = body.get("item_song") if isinstance(body, dict) else None
    if not isinstance(items, list):
        return out
    for s in items:
        if not isinstance(s, dict):
            continue
        mid = str(s.get("mid", "") or "")
        f = s.get("file")
        if not mid or not isinstance(f, dict):
            continue
        pay = s.get("pay") if isinstance(s.get("pay"), dict) else {}
        paydown = int(pay.get("pay_down", 0) or 0)
        singers = s.get("singer") if isinstance(s.get("singer"), list) else []
        artist = "/".join(str(a.get("name", "")) for a in singers if isinstance(a, dict))
        al = s.get("album") if isinstance(s.get("album"), dict) else {}
        album = str(al.get("name", "") or "")
        albummid = str(al.get("mid", "") or al.get("albummid", "") or s.get("albummid", "") or "")
        prefix, ext, sizeb = "", "", 0
        for t in QQ_TIERS:
            sz = int(f.get(t[2], 0) or 0)
            if sz > 0 and paydown == 0:
                prefix, ext, sizeb = t[0], t[1], sz
                break
        song = Song(
            "qq", mid + "#" + prefix, str(s.get("name", "") or ""), artist, album,
            int(s.get("interval", 0) or 0), ext, sizeb, _qq_cover(albummid), {"mid": mid},
        )
        out.append(song)
    return out


def search_qq(keyword: str, limit: int = 5) -> List[Song]:
    """公开兜底 q36 会被短时限流 ⇒ 最多 4 次指数退避（300/600/1200ms）。"""
    wait = 0.3
    for i in range(4):
        rows = _qq_search_once(keyword, limit)
        if rows:
            return rows
        if i < 3:
            time.sleep(wait)
            wait *= 2
    return []


def _qq_vkey(mid: str, prefix: str) -> str:
    filename = prefix + mid + "." + {"F000": "flac", "A000": "ape", "O600": "ogg"}.get(prefix, "mp3")
    param = {
        "guid": QQ_GUID, "songmid": [mid], "songtype": [0], "uin": "0",
        "loginflag": 1, "platform": "20", "filename": [filename],
    }
    root = _qq_post(QQ_MOD_VKEY, QQ_METH_VKEY, param, "19", with_qimei=False)
    if not isinstance(root, dict):
        return ""
    mod = root.get("%s.%s" % (QQ_MOD_VKEY, QQ_METH_VKEY))
    if not isinstance(mod, dict):
        return ""
    data = mod.get("data") or {}
    sip = ""
    sla = data.get("sip") if isinstance(data, dict) else None
    if isinstance(sla, list):
        for x in sla:
            if x:
                sip = str(x)
                break
    purl = ""
    infos = data.get("midurlinfo") if isinstance(data, dict) else None
    if isinstance(infos, list):
        for info in infos:
            if isinstance(info, dict) and info.get("purl"):
                purl = str(info["purl"])
                break
    if not purl or not sip:
        return ""
    return sip + purl


def _qq_thirdparty(mid: str) -> Optional[Resolved]:
    for q in QQ_QUALITIES:
        root = _json_get(
            "https://api.vkeys.cn/music/tencent/song/link?mid=" + urllib.parse.quote(mid) + "&quality=%d" % q,
            timeout=20,
        )
        if isinstance(root, dict):
            link = str((root.get("data") or {}).get("url", "") or "")
            if link.startswith("http"):
                ext = _ext_from_url(link) or "flac"
                return Resolved(link, ext, max(http.head_size(link), 0), "第三方 vkeys[quality=%d]" % q)
    link2 = _redirect_target(
        "https://api.baka.plus/meting/?server=tencent&type=url&id=" + urllib.parse.quote(mid) + "&br=999000"
    )
    if link2:
        ext = _ext_from_url(link2) or "mp3"
        return Resolved(link2, ext, max(http.head_size(link2), 0), "第三方 baka meting")
    return None


def resolve_qq(song: Song, quality: str = "best") -> Optional[Resolved]:
    mid, want = _qq_parse_id(song.id)
    # 官方 vkey 优先（不带 QIMEI36 即稳定）：免费曲 M800 320k / M500 128k；F000 免登录 purl 为空
    prefixes = [want] if want else []
    for p in ("M800", "M500"):
        if p not in prefixes:
            prefixes.append(p)
    for p in prefixes:
        link = _qq_vkey(mid, p)
        if link:
            ext = {"F000": "flac", "A000": "ape", "O600": "ogg"}.get(p, "mp3")
            size = max(http.head_size(link, headers={"Referer": "https://y.qq.com/"}), 0)
            return Resolved(link, ext, size, "官方 vkey[%s]" % p)
    if quality == "best":
        got = _qq_thirdparty(mid)
        if got:
            return got
    return None


# ============================================================
# 酷狗
# ============================================================

KUGOU_SEARCH_API = "https://mobilecdn.kugou.com/api/v3/search/song?"
KUGOU_WEB_SEARCH_API = "https://songsearch.kugou.com/song_search_v2?"
KUGOU_CDN_API = "https://trackercdn.kugou.com/i/v2/"
KUGOU_BRS = ["2000", "999000"]


def _kugou_tier_ok(s: dict, hashkey: str, sizekey: str, paykey: str, pricekey: str, privkey: str) -> bool:
    if not str(s.get(hashkey, "") or ""):
        return False
    if int(s.get(sizekey, 0) or 0) <= 0:
        return False
    for k in (paykey, pricekey, privkey):
        if int(s.get(k, 0) or 0) != 0:
            return False
    return True


def _kugou_web_merge(songs: List[Song], keyword: str, limit: int):
    """Web 搜索（song_search_v2）：按 hash 对齐补 Res 母带档与封面；失败静默保持三档。"""
    try:
        q = http.encode_query({"format": "json", "keyword": keyword, "platform": "WebFilter", "page": "1", "pagesize": str(limit)})
        status, _h, raw = http.request("GET", KUGOU_WEB_SEARCH_API + q, timeout=20)
        if status != 200:
            return
        root = json.loads(raw.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        return
    lists = (((root or {}).get("data") or {}).get("lists")) or []
    if not isinstance(lists, list):
        return
    webmap = {}   # key(hash 大写) -> (ResFileHash 大写, ResFileSize)
    imgmap = {}   # key(hash 大写) -> Image(480)
    for s in lists:
        if not isinstance(s, dict):
            continue
        rh = str(s.get("ResFileHash", "") or "").upper()
        rs = int(s.get("ResFileSize", 0) or 0)
        keys = [
            str(s.get("FileHash", "") or "").upper(),
            str(s.get("HQFileHash", "") or "").upper(),
            str(s.get("SQFileHash", "") or "").upper(),
        ]
        if rh and rs > 0:
            for k in keys:
                if k:
                    webmap[k] = (rh, rs)
        img = str(s.get("Image", "") or s.get("AlbumImage", "") or "")
        if img and "imge.kugou.com/stdmusic" in img:
            img = img.replace("{size}", "480")
            for k in keys + [rh]:
                if k:
                    imgmap[k] = img
    for song in songs:
        key = song.id.upper()
        if key in imgmap and not song.cover:
            song.cover = imgmap[key]
        if key in webmap and song.ext:
            rh, rs = webmap[key]
            if rs > song.size:
                song.id = rh
                song.ext = "flac"
                song.size = rs


def search_kugou(keyword: str, limit: int = 5) -> List[Song]:
    q = http.encode_query({"format": "json", "keyword": keyword, "page": "1", "pagesize": str(limit), "showtype": "1"})
    root = _json_get(KUGOU_SEARCH_API + q, timeout=20)
    out: List[Song] = []
    if not isinstance(root, dict):
        return out
    data = root.get("data") or {}
    info = data.get("info") if isinstance(data, dict) else None
    if not isinstance(info, list):
        return out
    for s in info:
        if not isinstance(s, dict):
            continue
        h128 = str(s.get("hash", "") or "")
        if not h128:
            continue
        sgid, ext, sizeb = "", "", 0
        if _kugou_tier_ok(s, "sqhash", "sqfilesize", "pay_type_sq", "price_sq", "sqprivilege"):
            sgid, ext, sizeb = str(s["sqhash"]), "flac", int(s["sqfilesize"])
        elif _kugou_tier_ok(s, "320hash", "320filesize", "pay_type_320", "price_320", "320privilege"):
            sgid, ext, sizeb = str(s["320hash"]), "mp3", int(s["320filesize"])
        elif _kugou_tier_ok(s, "hash", "filesize", "pay_type", "price", "privilege"):
            sgid, ext, sizeb = h128, "mp3", int(s["filesize"])
        else:
            sgid = h128
        extra = {
            "h128": h128,
            "h320": str(s.get("320hash", "") or ""),
            "hsq": str(s.get("sqhash", "") or ""),
            "s128": int(s.get("filesize", 0) or 0),
            "s320": int(s.get("320filesize", 0) or 0),
            "ssq": int(s.get("sqfilesize", 0) or 0),
        }
        out.append(Song(
            "kugou", sgid, str(s.get("songname", "") or ""), str(s.get("singername", "") or ""),
            str(s.get("album_name", "") or ""), int(s.get("duration", 0) or 0), ext, sizeb, "", extra,
        ))
    if out:
        _kugou_web_merge(out, keyword, limit)
    return out


def kugou_cdn_url(audio_hash: str) -> str:
    return (
        KUGOU_CDN_API + "?cdnBackup=1&behavior=download&pid=1&cmd=21&appid=1001&hash="
        + audio_hash + "&key=" + mc.kugou_cdn_key(audio_hash)
    )


def _kugou_url_by_hash(h: str) -> Optional[Resolved]:
    if not h:
        return None
    root = _json_get(kugou_cdn_url(h), timeout=20)
    if not isinstance(root, dict):
        return None
    if int(root.get("status", -1) or -1) != 1:
        return None
    urls = root.get("mp3Url")
    if isinstance(urls, list):
        for u in urls:
            if u:
                link = str(u)
                ext = _ext_from_url(link) or "mp3"
                size = max(http.head_size(link), 0)
                return Resolved(link, ext, size, "官方 CDN")
    return None


def _kugou_baka(h: str) -> Optional[Resolved]:
    for br in KUGOU_BRS:
        link = _redirect_target(
            "https://api.baka.plus/meting/?server=kugou&type=url&id=" + urllib.parse.quote(h) + "&br=" + br
        )
        if link:
            ext = _ext_from_url(link) or "mp3"
            return Resolved(link, ext, max(http.head_size(link), 0), "第三方 baka meting[br=%s]" % br)
    return None


def resolve_kugou(song: Song, quality: str = "best") -> Optional[Resolved]:
    ex = song.extra or {}
    if quality == "high":
        candidates = [ex.get("h320"), ex.get("hsq"), song.id, ex.get("h128")]
    else:
        candidates = [song.id, ex.get("hsq"), ex.get("hres"), ex.get("h320"), ex.get("h128")]
    seen = set()
    for h in candidates:
        if not h or h in seen:
            continue
        seen.add(h)
        got = _kugou_url_by_hash(h)
        if got:
            return got
    return _kugou_baka(song.id)


# ============================================================
# 酷我
# ============================================================

KUWO_SEARCH_API = "https://www.kuwo.cn/search/searchMusicBykeyWord"
KUWO_HEADERS = {"Referer": "https://www.kuwo.cn/"}
KUWO_SIGNED_URL = "http://nmobi.kuwo.cn/mobi.s?f=web&type=convert_url_with_sign"
KUWO_SOURCES = [
    "kwplayerhd_ar_4.3.0.8_tianbao_T1A_qirui.apk",
    "kwplayercar_ar_6.0.0.9_B_jiakong_vh.apk",
    "kwplayercar_ar_6.0.1.0_apk_keluze.apk",
    "kwplayer_ar_4.4.2.7_B_nuoweida_vh.apk",
]
KUWO_PLAYABLE = ("mp3", "flac", "m4a", "ogg", "wav", "ape")
KUWO_OFFICIAL_UA = "okhttp/3.10.0"
_KUWO_TRIAL_SIZES = (252992, 208879)


def _kuwo_is_number(s: str) -> bool:
    if not s:
        return False
    dots = 0
    for ch in s:
        if ch == ".":
            dots += 1
            if dots > 1:
                return False
        elif not ch.isdigit():
            return False
    return True


def _kuwo_parse_cell_size(raw: str) -> int:
    s = (raw or "").strip().lower()
    if not s:
        return -1
    if s.endswith("kb"):
        factor, s = 1024.0, s[:-2]
    elif s.endswith("mb"):
        factor, s = 1048576.0, s[:-2]
    elif s.endswith("gb"):
        factor, s = 1073741824.0, s[:-2]
    elif s.endswith("b"):
        factor, s = 1.0, s[:-1]
    else:
        return -1
    s = s.strip()
    if not _kuwo_is_number(s):
        return -1
    return int(float(s) * factor)


def _kuwo_field_of(text: str, key: str) -> str:
    needle = key + ":"
    pos = text.find(needle)
    if pos < 0:
        return ""
    start = pos + len(needle)
    end = len(text)
    comma = text.find(",", start)
    semi = text.find(";", start)
    if comma >= 0 and comma < end:
        end = comma
    if semi >= 0 and semi < end:
        end = semi
    return text[start:end].strip()


def _kuwo_minfo_best(minfo: str, key: str) -> str:
    best = -1
    bestvalue = ""
    for level in (minfo or "").split(";"):
        size = _kuwo_parse_cell_size(_kuwo_field_of(level, "size"))
        if size > best:
            best = size
            bestvalue = _kuwo_field_of(level, key)
    return bestvalue


def _kuwo_minfo_best_size(minfo: str) -> int:
    best = -1
    for level in (minfo or "").split(";"):
        size = _kuwo_parse_cell_size(_kuwo_field_of(level, "size"))
        if size > best:
            best = size
    return 0 if best < 0 else best


def _kuwo_cover_from_short(short: str) -> str:
    s = (short or "").strip()
    if not s:
        return ""
    if s.startswith("120/"):
        s = "500/" + s[4:]
    low = s.lower()
    if low.startswith("http://") or low.startswith("https://"):
        return s
    return "https://img2.kuwo.cn/star/albumcover/" + s


def search_kuwo(keyword: str, limit: int = 5) -> List[Song]:
    params = {
        "vipver": "1", "client": "kt", "ft": "music", "cluster": "0", "strategy": "2012",
        "encoding": "utf8", "rformat": "json", "mobi": "1", "issubtitle": "1",
        "show_copyright_off": "1", "pn": "0", "rn": str(limit), "all": keyword,
    }
    root = _json_get(KUWO_SEARCH_API + "?" + http.encode_query(params), headers=KUWO_HEADERS, timeout=20)
    out: List[Song] = []
    if not isinstance(root, dict) or not isinstance(root.get("abslist"), list):
        return out
    for d in root["abslist"]:
        if not isinstance(d, dict):
            continue
        sid = str(d.get("MUSICRID", "") or "").replace("MUSIC_", "").strip()
        if not sid:
            continue
        minfo = str(d.get("MINFO", "") or "")
        ext = _kuwo_minfo_best(minfo, "format").lower()
        size = _kuwo_minfo_best_size(minfo)
        cover = _kuwo_cover_from_short(str(d.get("web_albumpic_short", "") or ""))
        out.append(Song(
            "kuwo", sid, str(d.get("SONGNAME", "") or ""), str(d.get("ARTIST", "") or ""),
            str(d.get("ALBUM", "") or ""), int(d.get("DURATION", 0) or 0), ext, size, cover,
        ))
    return out


def _kuwo_signed_br(fmt: str) -> str:
    if fmt in ("flac", "2000kflac"):
        return "2000kflac"
    if fmt in ("mp3128", "128kmp3"):
        return "128kmp3"
    return "320kmp3"


def _kuwo_signed_url(songid: str, fmt: str) -> Optional[Resolved]:
    """convert_url_with_sign + 4 条 client source 依次试；必须实测直链（挡 6 秒提示音/加密档）。"""
    br = _kuwo_signed_br(fmt)
    wantflac = fmt in ("flac", "2000kflac")
    for src in KUWO_SOURCES:
        api = KUWO_SIGNED_URL + "&br=" + br + "&rid=" + urllib.parse.quote(songid) + "&source=" + src + "&user=0"
        root = _json_get(api, timeout=15)
        if not isinstance(root, dict):
            continue
        if int(root.get("code", 0) or 0) != 200:
            continue
        d = root.get("data") or {}
        if not isinstance(d, dict):
            continue
        link = str(d.get("url", "") or "")
        if not link.startswith("http"):
            continue
        rfmt = str(d.get("format", "") or "").lower()
        if wantflac and rfmt != "flac":
            continue
        if rfmt not in KUWO_PLAYABLE:
            continue
        if not _ext_from_url(link):
            continue
        if int(d.get("bitrate", 0) or 0) <= 1:
            continue
        if not _link_ok(link, wantflac):
            continue
        ext = _ext_from_url(link)
        ok, total, _head = http.probe_audio(link)
        return Resolved(link, ext, total if (ok and total > 0) else 0, "官方 convert_url_with_sign")
    return None


def _kuwo_legacy_url(songid: str, fmt: str) -> Optional[Resolved]:
    """旧 DES 加密接口：mobi.s?f=kuwo&q=<encryptquery(...)>（okhttp UA，Chrome UA 会拿到空 body）。"""
    query = (
        "user=0&corp=kuwo&source=kwplayer_ar_5.1.0.0_B_jiakong_vh.apk&p2p=1&type=convert_url2&sig=0&format="
        + fmt + "&rid=" + songid
    )
    api = "http://mobi.kuwo.cn/mobi.s?f=kuwo&q=" + urllib.parse.quote(mc.kuwo_encrypt_query(query), safe="")
    try:
        status, _h, raw = http.request("GET", api, headers={"User-Agent": KUWO_OFFICIAL_UA}, timeout=20)
    except Exception:  # noqa: BLE001
        return None
    if status != 200:
        return None
    body = raw.decode("utf-8", "replace")
    link = ""
    for line in body.splitlines():
        line = line.strip()
        if not line.startswith("url="):
            continue
        cand = line[4:].strip()
        for sep in ("$", " "):
            idx = cand.find(sep)
            if idx >= 0:
                cand = cand[:idx]
        cand = cand.strip()
        if cand.startswith("http"):
            link = cand
            break
    if not link or not _ext_from_url(link):
        return None
    wantflac = fmt in ("flac", "2000kflac")
    if wantflac and _ext_from_url(link) != "flac":
        return None
    if not _link_ok(link, wantflac):
        return None
    ok, total, _head = http.probe_audio(link)
    return Resolved(link, _ext_from_url(link), total if (ok and total > 0) else 0, "官方 mobi DES")


def _kuwo_thirdparty(songid: str) -> Optional[Resolved]:
    for api in (
        "http://music.nxinxz.com/kw.php?id=" + urllib.parse.quote(songid) + "&level=lossless&type=json",
        "https://musicapi.haitangw.net/music/kw.php?id=" + urllib.parse.quote(songid) + "&level=lossless&type=json",
    ):
        root = _json_get(api, timeout=20)
        if not isinstance(root, dict):
            continue
        link = str((root.get("data") or {}).get("url", "") or "")
        if link.startswith("http") and _ext_from_url(link) and _link_ok(link, False):
            return Resolved(link, _ext_from_url(link), max(http.head_size(link), 0), "第三方聚合")
    return None


def resolve_kuwo(song: Song, quality: str = "best") -> Optional[Resolved]:
    order = ["flac", "mp3"] if quality != "high" else ["mp3", "flac"]
    for fmt in order:
        got = _kuwo_signed_url(song.id, fmt)
        if got:
            return got
        got = _kuwo_legacy_url(song.id, fmt)
        if got:
            return got
    return _kuwo_thirdparty(song.id)


# ============================================================
# 音乐库（yinyueku.cn，聚合播放器后端）
# ============================================================

YINYUEKU_API = "http://yinyueku.cn/api.php"


def _yinyueku_post(fields: dict):
    body = http.encode_query(fields).encode("utf-8")
    try:
        status, _h, raw = http.request(
            "POST", YINYUEKU_API, headers={"Content-Type": "application/x-www-form-urlencoded"},
            data=body, timeout=20,
        )
    except Exception:  # noqa: BLE001
        return None
    if status != 200:
        return None
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        return None


def _yinyueku_make_id(usrc: str, sid: str, sign: str, lyric_id: str, pic_id: str = "") -> str:
    base = "%s#%s#%s#%s" % (usrc, sid, sign, lyric_id)
    return base + ("#" + pic_id if pic_id else "")


def _yinyueku_parse_id(songid: str):
    parts = songid.split("#")
    while len(parts) < 5:
        parts.append("")
    return parts[0], parts[1], parts[2], parts[3], parts[4]


def search_yinyueku(keyword: str, limit: int = 5) -> List[Song]:
    arr = _yinyueku_post({"types": "search", "count": str(limit), "pages": "1", "name": keyword})
    out: List[Song] = []
    if not isinstance(arr, list):
        return out
    for s in arr:
        if not isinstance(s, dict):
            continue
        sid = str(s.get("id", "") or "")
        usrc = str(s.get("source", "") or "")
        if not sid or not usrc:
            continue
        sign = str(s.get("sign", "") or "")
        lyric_id = str(s.get("lyric_id", "") or sid)
        artist = ""
        ar = s.get("artist")
        if isinstance(ar, list):
            artist = "/".join(str(a) for a in ar if a)
        cid = _yinyueku_make_id(usrc, sid, sign, lyric_id, str(s.get("pic_id", "") or ""))
        out.append(Song(
            "yinyueku", cid, str(s.get("name", "") or ""), artist, str(s.get("album", "") or ""),
            0, "", 0, "", {"usrc": usrc, "sid": sid, "sign": sign},
        ))
    return out


def resolve_yinyueku(song: Song, quality: str = "best") -> Optional[Resolved]:
    usrc, sid, sign, _lyric, _pic = _yinyueku_parse_id(song.id)
    if not usrc or not sid:
        return None
    root = _yinyueku_post({"types": "url", "id": sid, "source": usrc, "sign": sign})
    link = ""
    if isinstance(root, dict):
        link = str(root.get("url", "") or "").strip()
    if not link.startswith("http"):
        return None
    ext = _ext_from_url(link) or "mp3"
    return Resolved(link, ext, max(http.head_size(link), 0), "音乐库聚合[%s]" % usrc)


# ============================================================
# 统一入口
# ============================================================

_SEARCHERS = {
    "netease": search_netease,
    "qq": search_qq,
    "kugou": search_kugou,
    "kuwo": search_kuwo,
    "yinyueku": search_yinyueku,
}
_RESOLVERS = {
    "netease": resolve_netease,
    "qq": resolve_qq,
    "kugou": resolve_kugou,
    "kuwo": resolve_kuwo,
    "yinyueku": resolve_yinyueku,
}


def search(source: str, keyword: str, limit: int = 5) -> List[Song]:
    fn = _SEARCHERS.get(source)
    if fn is None:
        raise ValueError("unknown source: " + source)
    for attempt in range(2):
        try:
            rows = fn(keyword, limit)
        except Exception:  # noqa: BLE001
            rows = []
        if rows or attempt == 1:
            return rows
        time.sleep(0.5)  # 偶发网络抖动/限流：隔 0.5s 再试一次
    return []


def resolve(song: Song, quality: str = "best") -> Optional[Resolved]:
    fn = _RESOLVERS.get(song.source)
    if fn is None:
        return None
    try:
        return fn(song, quality)
    except Exception:  # noqa: BLE001
        return None
