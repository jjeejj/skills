"""selftest.py — 离线金标回归（不需要网络）

所有向量为离线回归金标（2026-12-27 实测固定）；改算法后必须逐字节一致。
运行：python3 tests/selftest.py
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

import md_crypto as c  # noqa: E402

PASS = 0
FAIL = 0


def check(name, ok, got=None, want=None):
    global PASS, FAIL
    if ok:
        PASS += 1
        print("  PASS  " + name)
    else:
        FAIL += 1
        print("  FAIL  " + name)
        if got is not None:
            print("        got  = " + repr(got))
            print("        want = " + repr(want))


def eq(name, got, want):
    check(name, got == want, got, want)


# ---------------- 网易 weapi ----------------
PLAIN = '{"a":1}'
GOLD_AES1 = "U7nqija8yGUt9t6SPGXNjQ=="
GOLD_PARAMS = "YAwRl+G2bY1p+OPVaNP5X8s9Uhpi3XTuYj7MQLpJqic="
GOLD_ENCSEC = (
    "140045a002b91307e676d6ffa2aeb6db1ebf4fb93efbb4b5bcb4130cbbf58f0492d8beae356e0797f638618aff2b6874"
    "c4cc55ccc3c150c63d7acb1f3219533599ff220fe2c0c8d2e0fc04e3d8b0a1734028169acee3d66f14eb41453b746236"
    "c6ed368f7de91ab749474d540f5744497849353f7dc2c05d4461fdb9b5de86d2"
)
GOLD_ESCAPED = (
    "params=YAwRl%2BG2bY1p%2BOPVaNP5X8s9Uhpi3XTuYj7MQLpJqic%3D&encSecKey=" + GOLD_ENCSEC
)

print("=== 网易云 weapi 金标 ===")
eq("单轮 AES-128-CBC + base64", c.netease_aes_once(PLAIN, c.NETEASE_KEY_ONE), GOLD_AES1)
eq("两轮 AES = params", c.netease_weapi_params(PLAIN), GOLD_PARAMS)
eq("encSecKey（RSA）", c.netease_rsa_encrypt(c.NETEASE_KEY_TWO), GOLD_ENCSEC)
check("encSecKey 长度 = 256", len(c.netease_rsa_encrypt(c.NETEASE_KEY_TWO)) == 256)
eq("weapibody 转义", c.netease_weapi_body(PLAIN), GOLD_ESCAPED)
check(
    "两轮结果可复现",
    c.netease_weapi_params('{"s":"晴天"}') == c.netease_weapi_params('{"s":"晴天"}'),
)

# ---------------- 酷狗 cdnkey ----------------
print("=== 酷狗 CDN key 金标 ===")
eq(
    "cdnkey(128 档)",
    c.kugou_cdn_key("b3a52a7a958bf0aed0ebfba2e9a818b7"),
    "424f29553d15bf73b64402eda7c4f7e4",
)
eq(
    "cdnkey(flac 档)",
    c.kugou_cdn_key("857879479e698d729640a5716dc3e56f"),
    "ced4966efac362219f9d884dfe8303ec",
)

# ---------------- 酷我 DES 变体 ----------------
print("=== 酷我 DES 变体金标 ===")
KW_VECTORS = [
    ("A", "95107a178705ab6e", "lRB6F4cFq24="),
    ("ABCDEFG", "73bdbc82ee419139", "c728gu5BkTk="),
    ("ABCDEFGH", "a0f03aec7f26f6f46a63488853e41dd1", "oPA67H8m9vRqY0iIU+Qd0Q=="),
    ("ABCDEFGHI", "a0f03aec7f26f6f481bb1496b8e14135", "oPA67H8m9vSBuxSWuOFBNQ=="),
    ("0123456789abcdef", "747dbedb1b9dd64a483c7a4d984c81fb6a63488853e41dd1", "dH2+2xud1kpIPHpNmEyB+2pjSIhT5B3R"),
]
for plain, hex_gold, b64_gold in KW_VECTORS:
    eq("crypt(%r) 原始字节" % plain, c.kw_crypt_bytes(plain.encode()).hex(), hex_gold)
    eq("encryptquery(%r) base64" % plain, c.kuwo_encrypt_query(plain), b64_gold)

# ---------------- QQ QIMEI 报文 ----------------
print("=== QQ QIMEI 报文结构 ===")
hdrs, body = c.qq_qimei_payload(ts=1700000000)
check("headers 含 sign/appid", "sign" in hdrs and hdrs.get("appid") == c.QQ_PROXY_APPID)
try:
    import json

    obj = json.loads(body)
    qp = obj.get("qimeiParams", {})
    check(
        "body 结构完整",
        set(qp.keys()) == {"key", "params", "time", "nonce", "sign", "extra"}
        and qp.get("time") == "1700000000"
        and len(qp.get("key", "")) > 100,
    )
    check("extra 二次编码", isinstance(qp.get("extra"), str) and "appKey" in qp.get("extra"))
except Exception as e:  # noqa: BLE001
    check("body 是合法 JSON: %s" % e, False)

# 兜底值长度 36
check("FALLBACK_Q36 长度 36", len(c.QQ_FALLBACK_Q36) == 36)

# ---------------- 歌词处理（LRC 解析 / 译文合并 / 模式过滤） ----------------
print("=== 歌词处理金标 ===")
import md_lyrics as ly  # noqa: E402


def esc(x):
    return x.replace("\r\n", "|").replace("\n", "|")


def eq_esc(name, got, want):
    check(name + " [esc]", esc(got) == esc(want), esc(got), esc(want))


eq("tagof 常规", ly.tagof("[00:12.345]你好"), "[00:12.345]")
eq("tagof 跳过前导空白", ly.tagof("  [00:12.34]x"), "[00:12.34]")
eq("tagof 元信息不认", ly.tagof("[ti:标题]"), "")
eq("tagof 非法时间不认", ly.tagof("[01:xx]乱码"), "")
eq("aftertag 取文本", ly.aftertag("[00:12.34]原文一", "[00:12.34]"), "原文一")

eq_esc("译文并进原文（两行都并）",
       ly.merge_translation("[00:12.34]原文一\n[00:20.00]原文二\n",
                            "[00:12.34]译文一\n[00:20.00]译文二\n"),
       "[00:12.34]原文一\r\n[00:12.34]译文一\r\n[00:20.00]原文二\r\n[00:20.00]译文二\r\n")
eq_esc("译文缺一行只并那一行",
       ly.merge_translation("[00:12.34]原文一\n[00:20.00]原文二\n", "[00:12.34]译文一\n"),
       "[00:12.34]原文一\r\n[00:12.34]译文一\r\n[00:20.00]原文二\r\n")
eq("无译文原文原样",
   ly.merge_translation("[00:12.34]原文一\n[00:20.00]原文二\n", ""),
   "[00:12.34]原文一\n[00:20.00]原文二\n")
eq_esc("元信息行跳过",
       ly.merge_translation("[ti:歌名]\n[00:12.34]原文一\n", "[00:12.34]译文一\n[ar:歌手]\n译文垃圾\n"),
       "[ti:歌名]\n[00:12.34]原文一\n[00:12.34]译文一\n")
eq_esc("行首空格 + 标签",
       ly.merge_translation("[00:12.34]原文一\n", "  [00:12.34]译文一\n"),
       "[00:12.34]原文一\n[00:12.34]译文一\n")
eq_esc("标签后无文字不算译文",
       ly.merge_translation("[00:12.34]原文一\n[00:20.00]原文二\n", "[00:12.34]\n"),
       "[00:12.34]原文一\n[00:20.00]原文二\n")
eq_esc("非法时间形状不认",
       ly.merge_translation("[00:09]好的\n", "[01:xx]乱码\n[12]乱码\n"),
       "[00:09]好的\n")
eq_esc("空行不炸、末尾不多空行",
       ly.merge_translation("\n[00:12.34]原文一\n\n", "\n[00:12.34]译文一\n\n"),
       "[00:12.34]原文一\n[00:12.34]译文一\n")
merged = ly.merge_translation("[00:12.34]原文一\n", "[00:12.34]译文一\n")
check("并译文后仅 CRLF（无裸 LF）", "\n" not in merged.replace("\r\n", ""), repr(merged))

eq_esc("compose orig 只要原文", ly.compose_lrc("[00:01.00]a\n[00:02.00]b\n", "[00:01.00]A\n", "orig"),
       "[00:01.00]a\n[00:02.00]b\n")
eq_esc("compose trans 只要译文", ly.compose_lrc("[00:01.00]a\n[00:02.00]b\n", "[00:01.00]A\n", "trans"),
       "[00:01.00]A\n")
eq_esc("compose trans 无译文退回原文", ly.compose_lrc("[00:01.00]a\n", "", "trans"), "[00:01.00]a\n")
eq_esc("compose both 合并", ly.compose_lrc("[00:01.00]a\n", "[00:01.00]A\n", "both"), "[00:01.00]a\n[00:01.00]A\n")

inter = "[00:01.00]原文\n[00:01.00]译文\n[00:02.00]原文2\n"
eq_esc("混排译文 orig", ly.filter_interleaved(inter, "orig"), "[00:01.00]原文\n[00:02.00]原文2\n")
eq_esc("混排译文 trans", ly.filter_interleaved(inter, "trans"), "[00:01.00]译文\n")
check("酷我参数加密非空且转义 +", "%2B" in ly.kuwo_lyric_params("228908") or len(ly.kuwo_lyric_params("228908")) > 20)
check("酷我响应头校验（非 tp=content 拒绝）", ly.decode_kuwo_lyric_body(b"TP=DENY REQUEST") == "")

# ---------------- MV（md_mv 纯逻辑） ----------------
print("=== MV 逻辑金标 ===")
import md_mv as mv  # noqa: E402

eq("酷狗 MV key（md5(hash+kugoumvcloud)）", mv.kugou_mv_key("3b1f32c55f9774501794213c09168a18"), "c882d47dcd9141f41520a298014aaa75")
eq("酷狗 MV key 大小写不敏感（统一大写）", mv.kugou_mv_key("3B1F32C55F9774501794213C09168A18"), "c882d47dcd9141f41520a298014aaa75")

NE_TIERS = ["1080", "720", "480", "240"]
eq("网易档位 best", mv.tier_order("best", NE_TIERS), NE_TIERS)
eq("网易档位 720（可降级）", mv.tier_order("720", NE_TIERS), ["720", "480", "240"])
eq("网易档位 480（可降级）", mv.tier_order("480", NE_TIERS), ["480", "240"])

# QQ 未登录实测 3 档 = 360P / 480P / 720P（1080P 档 code!=0）
eq("QQ 档位索引 480（3档→中档）", mv.qq_tier_index("480", 3), 1)
eq("QQ 档位索引 720（3档→最大档/720P）", mv.qq_tier_index("720", 3), 2)
eq("QQ 档位索引 1080（未登录最大仍 720P）", mv.qq_tier_index("1080", 3), 2)
eq("QQ 档位索引 best 取最大", mv.qq_tier_index("best", 3), 2)
eq("QQ 档位只有一档", mv.qq_tier_index("1080", 1), 0)
eq("QQ 档位两档取 720（最大）", mv.qq_tier_index("720", 2), 1)
eq("QQ 档位两档取 480（最小）", mv.qq_tier_index("480", 2), 0)
eq("酷狗 1080 首选 rq（1080P）", mv.KUGOU_Q_ORDER["1080"][0], "rq")
eq("酷狗 720 首选 sq（720P）", mv.KUGOU_Q_ORDER["720"][0], "sq")
eq("酷狗 480 首选 sd（480P）", mv.KUGOU_Q_ORDER["480"][0], "sd")
eq("酷狗 best 顺序 rq→sq→hd→sd", mv.KUGOU_Q_ORDER["best"], ["rq", "sq", "hd", "sd"])

import tempfile  # noqa: E402

_td = tempfile.mkdtemp()
_p1 = os.path.join(_td, "a.mp4")
with open(_p1, "wb") as f:
    f.write(b"\x00\x00\x00 ftypisom")
check("verify_video 认 mp4(ftyp)", mv.verify_video(_p1))
_p2 = os.path.join(_td, "b.mkv")
with open(_p2, "wb") as f:
    f.write(b"\x1a\x45\xdf\xa3mkv")
check("verify_video 认 mkv", mv.verify_video(_p2))
_p3 = os.path.join(_td, "c.mp4")
with open(_p3, "wb") as f:
    f.write(b"<html>error</html>")
check("verify_video 拒 HTML 错误页", not mv.verify_video(_p3))
import shutil  # noqa: E402

shutil.rmtree(_td, ignore_errors=True)

# ---------------- 纯函数解析/工具（md_providers / md_http / musicdl） ----------------
print("=== 解析与工具纯函数 ===")
import md_http as mh  # noqa: E402
import md_providers as mp  # noqa: E402
import musicdl as cli  # noqa: E402

eq("Content-Range 解析 206", mh.range_total("bytes 0-63/55397039"), 55397039)
eq("Content-Range 解析 416", mh.range_total("bytes */252992"), 252992)
eq("Content-Range 非法", mh.range_total("bytes 0-63/*"), -1)
eq("Content-Range 空", mh.range_total(""), -1)

eq("酷我尺寸 43.64Mb", mp._kuwo_parse_cell_size("43.64Mb"), int(43.64 * 1048576))
eq("酷我尺寸 999.06Kb", mp._kuwo_parse_cell_size("999.06Kb"), int(999.06 * 1024))
eq("酷我尺寸 zpMb 脏值", mp._kuwo_parse_cell_size("zpMb"), -1)
eq("酷我尺寸 空", mp._kuwo_parse_cell_size(""), -1)
eq("酷我 MINFO 取最大档 format",
   mp._kuwo_minfo_best("level:a,format:mp3,size:3.5Mb;level:b,format:flac,size:52.83Mb", "format"), "flac")
eq("酷我 MINFO 脏档不参与比较",
   mp._kuwo_minfo_best("level:a,format:zp,size:zpMb;level:b,format:mp3,size:7.73Mb", "format"), "mp3")

eq("QQ 复合 id 解析", list(mp._qq_parse_id("0039MnYb0qxYhV#F000")), ["0039MnYb0qxYhV", "F000"])
eq("QQ 裸 id 默认 M500", list(mp._qq_parse_id("0039MnYb0qxYhV")), ["0039MnYb0qxYhV", "M500"])
eq("QQ 空前缀默认 M500", list(mp._qq_parse_id("0039MnYb0qxYhV#")), ["0039MnYb0qxYhV", "M500"])
eq("网易封面换 500 档", mp._netease_cover_with_size("http://p1.music.126.net/a.jpg?x=1", 500),
   "http://p1.music.126.net/a.jpg?param=500y500")
eq("直链后缀识别（大写+query）", mp._ext_from_url("http://x/A.FLAC?foo=1"), "flac")
eq("直链后缀不认（加密档）", mp._ext_from_url("http://x/a.mflac"), "")

yyk_id = mp._yinyueku_make_id("netease", "123", "sign++", "456", "789")
eq("音乐库复合 id 5 段", yyk_id, "netease#123#sign++#456#789")
eq("音乐库复合 id 往返", list(mp._yinyueku_parse_id(yyk_id)), ["netease", "123", "sign++", "456", "789"])
eq("音乐库复合 id 4 段补空", mp._yinyueku_parse_id(mp._yinyueku_make_id("qq", "1", "s", "2"))[4], "")

eq("文件名清洗非法字符", cli.sanitize_filename('a/b:c*d?"e<f>g|h'), "a_b_c_d__e_f_g_h")
_check_kw = "晴天 周杰伦"
eq("rank_keyword 不匹配返回 -1", cli.rank_score(_check_kw, mp.Song("x", "1", "晴天", "别人")), -1)
check("rank_score 原唱排序高于翻唱",
      cli.rank_score(_check_kw, mp.Song("x", "1", "晴天", "周杰伦", "", "", 1000))
      > cli.rank_score(_check_kw, mp.Song("x", "1", "晴天 (翻唱)", "路人", "", "", 1000)))
check("rank_score 关键词语气词自身不被降权",
      cli.rank_score("晴天 翻唱", mp.Song("x", "1", "晴天 (翻唱)", "路人")) > 0)
check("rank_score 歌手分段命中（G.E.M.邓紫棋 命中 邓紫棋）",
      cli.rank_score("光年之外 邓紫棋", mp.Song("x", "1", "光年之外", "G.E.M.邓紫棋", "", "", 1000))
      > cli.rank_score("光年之外 邓紫棋", mp.Song("x", "1", "光年之外", "别人", "", "", 1000)))
check("rank_score 未点名的括注版本降权（热爱版 < 原版）",
      cli.rank_score("光年之外 邓紫棋", mp.Song("x", "1", "光年之外 (热爱版)", "G.E.M.邓紫棋/艾热 AIR", "", "", 1000))
      < cli.rank_score("光年之外 邓紫棋", mp.Song("x", "1", "光年之外", "G.E.M.邓紫棋", "", "", 1000)))
check("rank_score 过短片段降权（54s 片段 < 240s 完整版）",
      cli.rank_score("孤勇者 陈奕迅", mp.Song("x", "1", "孤勇者", "陈奕迅", duration=54, size=1000))
      < cli.rank_score("孤勇者 陈奕迅", mp.Song("x", "1", "孤勇者", "陈奕迅", duration=240, size=1000)))
check("rank_score 歌手精确匹配高于联合署名",
      cli.rank_score("孤勇者 陈奕迅", mp.Song("x", "1", "孤勇者", "陈奕迅", "", "", 1000))
      > cli.rank_score("孤勇者 陈奕迅", mp.Song("x", "1", "孤勇者", "陈奕迅、新乐府民乐气氛组", "", "", 1000)))
check("rank_score 关键词点名了括注版本则不降权",
      cli.rank_score("光年之外 热爱版", mp.Song("x", "1", "光年之外 (热爱版)", "G.E.M.邓紫棋/艾热 AIR", "", "", 1000))
      > cli.rank_score("光年之外 热爱版", mp.Song("x", "1", "光年之外", "G.E.M.邓紫棋", "", "", 1000)))

print()
print("结果：%d 通过，%d 失败" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
