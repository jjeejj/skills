#!/usr/bin/env python3
"""musicdl.py — 多平台音乐搜索 / 取直链 / 下载（AI 用 CLI）

用法：
  python3 musicdl.py search  <关键词> [--sources netease,qq,kugou,kuwo,yinyueku] [-n 5] [--json]
  python3 musicdl.py download <关键词> [-s ...] [-n 5] [-o DIR] [--quality best|high|any]
                                       [--pick netease:2] [--tries 3] [--json]
  python3 musicdl.py url <source> <id> [--quality best|high|any] [--json]
  python3 musicdl.py lyric <source> <id> [--name N] [--artist A] [--duration S] [--mode both|orig|trans] [-o FILE]
  python3 musicdl.py mv search <关键词> [-s netease,qq,kugou] [-n 5] [--json]
  python3 musicdl.py mv download <关键词> [-s ...] [-n 5] [-o DIR] [--quality best|1080|720|480] [--pick src:idx] [--json]
  python3 musicdl.py mv url <source> <id> [--quality ...] [--json]
  python3 musicdl.py sources

quality（歌曲）:
  best（默认）优先无损（flac/ape，含第三方聚合）→ 失败回落平台最高可用
  high       跳过第三方，直接取平台 320k mp3（体积小、更稳）
  any        同 high 的取链路径（保留旧参数兼容）
MV quality：best | 1080 | 720 | 480（按平台档位从高到低尝试，逐级降级）
输出目录默认 ~/Music
"""

import argparse
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import md_http as http  # noqa: E402
import md_lyrics as L  # noqa: E402
import md_mv as MV  # noqa: E402
import md_providers as P  # noqa: E402

SOURCE_PRIORITY = {"netease": 0, "qq": 1, "kugou": 2, "kuwo": 3, "yinyueku": 4}
VARIANT_WORDS = [
    "翻唱", "cover", "原唱", "翻自", "伴奏", "remix", "dj", "live", "现场",
    "女声", "男声", "纯音乐", "钢琴版", "加速", "降调", "片段", "试听", "intro",
]
_ILLEGAL = '\\/:*?"<>|'


def sanitize_filename(raw: str) -> str:
    out = "".join("_" if ch in _ILLEGAL or ord(ch) < 32 else ch for ch in raw).strip()
    out = re.sub(r"\s+", " ", out)
    return out.strip(" .")[:150] or "untitled"


def rank_score(keyword: str, song) -> float:
    """关键词全 token 命中才算候选；同名/歌手命中加分，翻唱/版本类词降权。"""
    kw = keyword.lower().strip()
    tokens = [t for t in kw.split() if t]
    if not tokens:
        return -1
    name = (song.name or "").lower()
    artist = (song.artist or "").lower()
    album = (song.album or "").lower()
    hay = name + " " + artist + " " + album
    if not all(t in hay for t in tokens):
        return -1
    score = 1.0
    for t in tokens:
        if t in name:
            score += 1.0
        elif t in artist:
            score += 1.0
    if name.strip() == kw:
        score += 2.0
    # 歌手命中：歌手字段按 / 、 空格 分段，任一段与关键词 token 互相包含即加分
    for part in re.split(r"[/、,，&\s]+", artist):
        if part and any(t in part or part in t for t in tokens):
            score += 1.5
            break
    # 歌手精确等于关键词里的歌手名（单独署名）优先于联合署名（如 陈奕迅 vs 陈奕迅、某某）
    if artist.strip() and artist.strip() in tokens:
        score += 1.0
    for w in VARIANT_WORDS:
        if w in name and w not in kw:
            score -= 1.2
            break
    # 标题括注版本（如 "光年之外 (热爱版)"）而关键词没提 ⇒ 降权，优先原版
    for m in re.findall(r"[\(（][^\)）]*[\)）]", song.name or ""):
        inner = m.strip("()（） ").lower()
        if inner and inner not in kw:
            score -= 1.0
            break
    if song.size > 0:
        score += 0.3
    # 时长明显过短（试听片段 / 预告 / 花絮，几十秒）⇒ 降权，避免排在完整版前面
    dur = getattr(song, "duration", 0) or 0
    if 0 < dur < 90:
        score -= 1.5
    return score


def do_search(sources, keyword, limit):
    results = {}
    for src in sources:
        t0 = time.time()
        rows = P.search(src, keyword, limit)
        results[src] = rows
        print("[%s] %d 条 (%.1fs)" % (src, len(rows), time.time() - t0), file=sys.stderr)
    return results


def print_rows(results, limit):
    for src, rows in results.items():
        if not rows:
            print("\n== %s: 无结果" % src)
            continue
        print("\n== %s" % src)
        for i, s in enumerate(rows[:limit], 1):
            print("  [%s:%d] %s" % (src, i, s.display()))


def pick_song(results, pick: str):
    """--pick 形如 netease:2（1-based 序号）或 netease:<id>"""
    if ":" not in pick:
        raise SystemExit("--pick 格式应为 <source>:<序号或id>，例如 netease:2")
    src, key = pick.split(":", 1)
    rows = results.get(src) or []
    if key.isdigit():
        idx = int(key)
        if 1 <= idx <= len(rows):
            return rows[idx - 1]
        raise SystemExit("%s 只有 %d 条结果，序号 %s 越界（该音源需包含在 -s 里，默认 -s 不含 yinyueku）" % (src, len(rows), key))
    for s in rows:
        if s.id == key:
            return s
    raise SystemExit("在 %s 的结果里找不到 id=%s（该音源需包含在 -s 里）" % (src, key))


def rank_candidates(results, keyword):
    cands = []
    for src, rows in results.items():
        for i, s in enumerate(rows):
            sc = rank_score(keyword, s)
            if sc < 0:
                continue
            cands.append((sc, -SOURCE_PRIORITY.get(src, 9), -i, s))
    cands.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    return [c[3] for c in cands]


def cmd_search(args):
    sources = parse_sources(args.sources)
    results = do_search(sources, args.keyword, args.limit)
    if args.json:
        out = {src: [s.__dict__ for s in rows] for src, rows in results.items()}
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print_rows(results, args.limit)
    return 0


def cmd_url(args):
    song = P.Song(args.source, args.id)
    t0 = time.time()
    r = P.resolve(song, args.quality)
    if not r:
        if args.json:
            print(json.dumps({"ok": False, "error": "取直链失败"}, ensure_ascii=False))
        else:
            print("取直链失败: %s %s" % (args.source, args.id))
        return 1
    if args.json:
        print(json.dumps({"ok": True, "url": r.url, "ext": r.ext, "size": r.size, "note": r.note}, ensure_ascii=False))
    else:
        print("直链: %s" % r.url)
        print("格式: %s  大小: %s  来源: %s  (%.1fs)" % (r.ext, P.human_size(r.size) or "?", r.note, time.time() - t0))
    return 0


def cmd_download(args):
    def log(msg=""):
        print(msg, file=sys.stderr if args.json else sys.stdout)

    sources = parse_sources(args.sources)
    outdir = os.path.expanduser(args.out)
    results = do_search(sources, args.keyword, args.limit)

    if args.pick:
        candidates = [pick_song(results, args.pick)]
    else:
        candidates = rank_candidates(results, args.keyword)
        if not candidates:
            msg = "没有找到匹配「%s」的歌曲（各源结果见 stderr 或先跑 search）" % args.keyword
            if args.json:
                print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
            else:
                print(msg)
            return 1
        candidates = candidates[:max(args.tries, 1)]

    log("\n候选：")
    for i, s in enumerate(candidates, 1):
        log("  %d. [%s] %s  (id=%s)" % (i, s.source, s.display(), s.id))

    for idx, song in enumerate(candidates, 1):
        log("\n>> 尝试 %d/%d: [%s] %s - %s" % (idx, len(candidates), song.source, song.name, song.artist))
        t0 = time.time()
        r = P.resolve(song, args.quality)
        if not r:
            log("   取直链失败（付费/无版权/接口不可用），换下一候选")
            continue
        log("   直链来源: %s  格式: %s  大小: %s  (%.1fs)" % (r.note, r.ext, P.human_size(r.size) or "?", time.time() - t0))
        ext = r.ext or song.ext or "mp3"
        label = " - ".join(x for x in (song.name, song.artist) if x) or "untitled"
        fname = sanitize_filename(label) + "." + ext
        dest = os.path.join(outdir, fname)
        t1 = time.time()
        try:
            n = download_with_retry(r.url, dest, _download_headers(song.source), expected=r.size)
        except http.HttpError as e:
            log("   下载失败: %s，换下一候选" % e)
            continue
        if n <= 0:
            log("   下载字节数为 0，换下一候选")
            continue
        log("   已保存: %s (%s, %.1fs)" % (dest, P.human_size(n), time.time() - t1))
        lyric_path = ""
        if args.lyric:
            lyric_path = save_lyric_for(song, dest, args.lyric_mode)
            if lyric_path:
                log("   歌词: %s" % lyric_path)
            else:
                log("   歌词: 未取到（这首没有歌词或接口失败）")
        if args.json:
            rec = {
                "ok": True, "path": dest, "bytes": n, "ext": ext, "source": song.source,
                "name": song.name, "artist": song.artist, "album": song.album, "note": r.note,
            }
            if args.lyric:
                rec["lyric"] = lyric_path
            print(json.dumps(rec, ensure_ascii=False))
        return 0
    msg = "下载失败：所有候选都没能取到可下载的直链"
    if args.json:
        print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
    else:
        print("\n" + msg)
    return 1


def download_with_retry(url: str, dest: str, headers: dict = None, tries: int = 2, expected: int = 0) -> int:
    """下载（断点续传）失败重试一次；偶发连接中断不留 0 字节残局。expected=已知目标字节数（用于校验续传）。"""
    last = None
    for i in range(max(tries, 1)):
        try:
            n = http.download(url, dest, headers=headers, expected=expected)
            if n > 0:
                return n
        except http.HttpError as e:
            last = e
        if i + 1 < tries:
            time.sleep(0.5)
    if last is not None:
        raise last
    return 0


def save_lyric_for(song, audio_path: str, mode: str = "both") -> str:
    """取歌词并写到音频同目录同名 .lrc；返回路径，取不到返回 ""。"""
    text = L.fetch(song.source, song.id, song.name or "", song.artist or "", song.duration or 0, mode)
    if not text:
        return ""
    lrc_path = os.path.splitext(audio_path)[0] + ".lrc"
    try:
        L.save(text, lrc_path)
    except Exception:  # noqa: BLE001
        return ""
    return lrc_path


def cmd_lyric(args):
    text = L.fetch(args.source, args.id, args.name or "", args.artist or "", args.duration or 0, args.mode)
    if not text:
        msg = "未取到歌词（这首可能没有歌词/纯音乐，或接口失败）"
        if args.json:
            print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
        else:
            print(msg)
        return 1
    if args.out:
        path = os.path.expanduser(args.out)
        L.save(text, path)
        nbytes = len(text.encode("utf-8"))
        if args.json:
            print(json.dumps({"ok": True, "path": path, "bytes": nbytes}, ensure_ascii=False))
        else:
            print("已保存歌词: %s (%d 字)" % (path, len(text)))
    else:
        if args.json:
            print(json.dumps({"ok": True, "text": text, "bytes": len(text.encode("utf-8"))}, ensure_ascii=False))
        else:
            sys.stdout.write(text)
    return 0


def _download_headers(source: str) -> dict:
    if source == "netease":
        return {"Referer": "https://music.163.com/"}
    if source == "qq":
        return {"Referer": "https://y.qq.com/"}
    if source == "kuwo":
        return {"Referer": "https://www.kuwo.cn/"}
    return {}


def parse_sources(s: str):
    if not s:
        return ["netease", "qq", "kugou", "kuwo"]
    out = [x.strip() for x in s.split(",") if x.strip()]
    for x in out:
        if x not in P.SOURCES:
            raise SystemExit("未知音源: %s（可选: %s）" % (x, ", ".join(P.SOURCES)))
    return out


def parse_mv_sources(s: str):
    if not s:
        return ["netease", "qq", "kugou"]
    out = [x.strip() for x in s.split(",") if x.strip()]
    for x in out:
        if x not in MV.MV_SOURCES:
            raise SystemExit("未知 MV 音源: %s（可选: %s）" % (x, ", ".join(MV.MV_SOURCES)))
    return out


def pick_mv(results, pick: str):
    """--pick 形如 qq:2（1-based 序号）或 qq:<vid>"""
    if ":" not in pick:
        raise SystemExit("--pick 格式应为 <source>:<序号或id>，例如 qq:1")
    src, key = pick.split(":", 1)
    rows = results.get(src) or []
    if key.isdigit():
        idx = int(key)
        if 1 <= idx <= len(rows):
            return rows[idx - 1]
        raise SystemExit("%s 只有 %d 条结果，序号 %s 越界（该音源需包含在 -s 里）" % (src, len(rows), key))
    for mv in rows:
        if mv.id == key:
            return mv
    raise SystemExit("在 %s 的结果里找不到 id=%s（该音源需包含在 -s 里）" % (src, key))


def rank_mv_candidates(results, keyword):
    cands = []
    for src, rows in results.items():
        for i, mv in enumerate(rows):
            sc = rank_score(keyword, mv)
            if sc < 0:
                continue
            cands.append((sc, -SOURCE_PRIORITY.get(src, 9), -i, mv))
    cands.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    return [c[3] for c in cands]


def _mv_search_all(sources, keyword, limit):
    results = {}
    for src in sources:
        t0 = time.time()
        rows = MV.search(src, keyword, limit)
        results[src] = rows
        print("[%s] %d 条 (%.1fs)" % (src, len(rows), time.time() - t0), file=sys.stderr)
    return results


def cmd_mv_search(args):
    sources = parse_mv_sources(args.sources)
    results = _mv_search_all(sources, args.keyword, args.limit)
    if args.json:
        out = {src: [mv.__dict__ for mv in rows] for src, rows in results.items()}
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        for src, rows in results.items():
            if not rows:
                print("\n== %s: 无结果" % src)
                continue
            print("\n== %s" % src)
            for i, mv in enumerate(rows[:args.limit], 1):
                print("  [%s:%d] %s  (id=%s)" % (src, i, mv.display(), mv.id))
    return 0


def cmd_mv_url(args):
    mv = MV.Mv(args.source, args.id)
    t0 = time.time()
    r = MV.resolve(mv, args.quality)
    if not r:
        if args.json:
            print(json.dumps({"ok": False, "error": "取 MV 直链失败"}, ensure_ascii=False))
        else:
            print("取 MV 直链失败: %s %s" % (args.source, args.id))
        return 1
    if args.json:
        print(json.dumps({"ok": True, "url": r.url, "ext": r.ext, "size": r.size, "note": r.note}, ensure_ascii=False))
    else:
        print("直链: %s" % r.url)
        print("格式: %s  大小: %s  来源: %s  (%.1fs)" % (r.ext, P.human_size(r.size) or "?", r.note, time.time() - t0))
    return 0


def cmd_mv_download(args):
    def log(msg=""):
        print(msg, file=sys.stderr if args.json else sys.stdout)

    sources = parse_mv_sources(args.sources)
    outdir = os.path.expanduser(args.out)
    results = _mv_search_all(sources, args.keyword, args.limit)

    pre_resolved = {}
    if args.pick:
        candidates = [pick_mv(results, args.pick)]
    else:
        candidates = rank_mv_candidates(results, args.keyword)
        if not candidates:
            msg = "没有找到匹配「%s」的 MV（试试换关键词或先跑 mv search）" % args.keyword
            if args.json:
                print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
            else:
                print(msg)
            return 1
        candidates = candidates[:max(args.tries, 1)]
        if args.quality == "best" and len(candidates) > 1:
            # 最佳画质：各候选先取链（便宜），按文件体积从大到小试 —— 同一支 MV 不同源清晰度差很多
            # （实测《孤勇者》：网易只有 240P/18MB，酷狗 rq 档是 1080P/141MB）
            picked = []
            for order, mv in enumerate(candidates):
                rr = MV.resolve(mv, "best")
                if rr:
                    pre_resolved[id(mv)] = rr
                    picked.append((rr.size or 0, -order, mv))
            if picked:
                picked.sort(reverse=True)
                candidates = [x[2] for x in picked]

    log("\n候选：")
    for i, mv in enumerate(candidates, 1):
        log("  %d. [%s] %s  (id=%s)" % (i, mv.source, mv.display(), mv.id))

    for idx, mv in enumerate(candidates, 1):
        log("\n>> 尝试 %d/%d: [%s] %s - %s" % (idx, len(candidates), mv.source, mv.title, mv.artist))
        t0 = time.time()
        r = pre_resolved.get(id(mv)) or MV.resolve(mv, args.quality)
        if not r:
            log("   取直链失败（版权/清晰度受限/接口不可用），换下一候选")
            continue
        log("   直链来源: %s  格式: %s  大小: %s  (%.1fs)" % (r.note, r.ext, P.human_size(r.size) or "?", time.time() - t0))
        ext = r.ext or "mp4"
        label = (" - ".join(x for x in (mv.title, mv.artist) if x) or "mv") + "（MV）"
        fname = sanitize_filename(label) + "." + ext
        dest = os.path.join(outdir, fname)
        t1 = time.time()
        try:
            n = download_with_retry(r.url, dest, {"Referer": _mv_referer(mv.source)}, expected=r.size)
        except http.HttpError as e:
            log("   下载失败: %s，换下一候选" % e)
            continue
        if n <= 0:
            log("   下载字节数为 0，换下一候选")
            continue
        if not MV.verify_video(dest):
            log("   文件校验失败（不是有效的视频文件），删除并换下一候选")
            try:
                os.remove(dest)
            except OSError:
                pass
            continue
        log("   已保存: %s (%s, %.1fs)" % (dest, P.human_size(n), time.time() - t1))
        if args.json:
            print(json.dumps({
                "ok": True, "path": dest, "bytes": n, "ext": ext, "source": mv.source,
                "title": mv.title, "artist": mv.artist, "duration": mv.duration, "note": r.note,
            }, ensure_ascii=False))
        return 0
    msg = "下载失败：所有候选都没能取到可下载的 MV 直链"
    if args.json:
        print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
    else:
        print("\n" + msg)
    return 1


def _mv_referer(source: str) -> str:
    if source == "netease":
        return "https://music.163.com/"
    if source == "qq":
        return "https://y.qq.com/"
    if source == "kugou":
        return "https://www.kugou.com/"
    return ""


def cmd_sources(_args):
    print("歌曲音源（按推荐优先级）: netease, qq, kugou, kuwo, yinyueku（默认不含 yinyueku）")
    print("  netease  网易云：weapi（两轮 AES + RSA）；exhigh 320k；best 先试第三方无损（qinglvai→haitangw）")
    print("  qq       QQ音乐：搜索带 QIMEI36 / vkey 取链不带（复合 id <songmid>#<音质前缀>）；官方 320k 为主")
    print("  kugou    酷狗：CDN key=md5(hash+\"kgcloudv2\") + song_search_v2 补 Res 母带档（免费曲常直出 flac）")
    print("  kuwo     酷我：convert_url_with_sign（4 个 client source）+ 旧 DES 兜底 + 第三方")
    print("  yinyueku 音乐库聚合站：api.php 免签名（仅 http）")
    print("MV 音源: netease, qq, kugou（mv search / mv download / mv url）")
    print("歌词: lyric <source> <id> 或 download --lyric")
    return 0


def build_parser():
    ap = argparse.ArgumentParser(description="多平台音乐搜索 / 下载（纯 Python 标准库）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("search", help="搜索各平台歌曲")
    sp.add_argument("keyword")
    sp.add_argument("-s", "--sources", default="netease,qq,kugou,kuwo")
    sp.add_argument("-n", "--limit", type=int, default=5)
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_search)

    dp = sub.add_parser("download", help="搜索并下载第一首可下载的歌")
    dp.add_argument("keyword")
    dp.add_argument("-s", "--sources", default="netease,qq,kugou,kuwo")
    dp.add_argument("-n", "--limit", type=int, default=5)
    dp.add_argument("-o", "--out", default="~/Music")
    dp.add_argument("--quality", choices=["best", "high", "any"], default="best")
    dp.add_argument("--pick", default="", help="指定候选，如 netease:2 或 netease:3465688742")
    dp.add_argument("--tries", type=int, default=3, help="自动模式最多尝试几个候选")
    dp.add_argument("--lyric", action="store_true", help="下载成功后顺带保存同名 .lrc 歌词")
    dp.add_argument("--lyric-mode", choices=["both", "orig", "trans"], default="both", help="歌词模式：双语(默认)/只要原文/只要译文")
    dp.add_argument("--json", action="store_true")
    dp.set_defaults(func=cmd_download)

    up = sub.add_parser("url", help="按 source+id 取直链")
    up.add_argument("source", choices=P.SOURCES)
    up.add_argument("id")
    up.add_argument("--quality", choices=["best", "high", "any"], default="best")
    up.add_argument("--json", action="store_true")
    up.set_defaults(func=cmd_url)

    lp = sub.add_parser("lyric", help="按 source+id 取歌词（LRC）")
    lp.add_argument("source", choices=P.SOURCES)
    lp.add_argument("id")
    lp.add_argument("--name", default="", help="歌名（酷狗歌词检索用，配合 hash）")
    lp.add_argument("--artist", default="")
    lp.add_argument("--duration", type=int, default=0)
    lp.add_argument("--mode", choices=["both", "orig", "trans"], default="both")
    lp.add_argument("-o", "--out", default="", help="写入文件（默认打印到 stdout）")
    lp.add_argument("--json", action="store_true")
    lp.set_defaults(func=cmd_lyric)

    mv = sub.add_parser("mv", help="MV（音乐视频）：搜索 / 下载 / 取直链（netease / qq / kugou）")
    mvsub = mv.add_subparsers(dest="mvcmd", required=True)

    mvs = mvsub.add_parser("search", help="搜索 MV")
    mvs.add_argument("keyword")
    mvs.add_argument("-s", "--sources", default="netease,qq,kugou")
    mvs.add_argument("-n", "--limit", type=int, default=5)
    mvs.add_argument("--json", action="store_true")
    mvs.set_defaults(func=cmd_mv_search)

    mvd = mvsub.add_parser("download", help="搜索并下载第一支可下载的 MV")
    mvd.add_argument("keyword")
    mvd.add_argument("-s", "--sources", default="netease,qq,kugou")
    mvd.add_argument("-n", "--limit", type=int, default=5)
    mvd.add_argument("-o", "--out", default="~/Music")
    mvd.add_argument("--quality", choices=["best", "1080", "720", "480"], default="best")
    mvd.add_argument("--pick", default="", help="指定候选，如 qq:1 或 qq:w0026q7f01a")
    mvd.add_argument("--tries", type=int, default=5, help="自动模式最多尝试几个候选（默认 5，先按体积挑最高清的）")
    mvd.add_argument("--json", action="store_true")
    mvd.set_defaults(func=cmd_mv_download)

    mvu = mvsub.add_parser("url", help="按 source+id 取 MV 直链")
    mvu.add_argument("source", choices=MV.MV_SOURCES)
    mvu.add_argument("id")
    mvu.add_argument("--quality", choices=["best", "1080", "720", "480"], default="best")
    mvu.add_argument("--json", action="store_true")
    mvu.set_defaults(func=cmd_mv_url)

    ls = sub.add_parser("sources", help="列出支持的音源")
    ls.set_defaults(func=cmd_sources)
    return ap


def main():
    args = build_parser().parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
