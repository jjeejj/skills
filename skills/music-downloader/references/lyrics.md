# 各平台歌词（LRC）

实现：`scripts/md_lyrics.py`（`fetch_*` 五个音源 + `tagof` / `aftertag` / `merge_translation` / `compose_lrc` / `filter_interleaved`）

入口：`musicdl.py lyric <source> <id> [--name --artist --duration] [--mode both|orig|trans] [-o FILE]`
以及 `download ... --lyric [--lyric-mode ...]`（音频落盘后存同名 `.lrc`）。

## LRC 合并口径（网易 / QQ / 音乐库共用）

- 原文与译文**分两份**返回（`lyric` + `tlyric`/`trans`）。
- 译文按**时间戳标签**并进原文：同一时间戳的译文行**紧跟在原文行后面**（两行同 tag，播放器浮层认这种形态）。
- 只认行首 `[mm:ss.xx]` 形状的时间戳；`[ti:]/[ar:]/[al:]/[by:]/[offset:]` 等元信息行两边都跳过。
- 标签后没有文字的译文行不算有效译文。
- 译文为空 / 解不出任何有效译文行 ⇒ 原文原样返回（不改行尾）。
- 落盘统一 **UTF-8 BOM + CRLF**（网易/QQ/音乐库）。
- `mode`：`both`（合并）/ `orig`（只要原文）/ `trans`（只要译文，没有译文则退回原文）。

## 网易云

```
POST https://music.163.com/weapi/song/lyric?csrf_token=
明文: {"id":"<songid>","lv":"-1","kv":"-1","tv":"-1","csrf_token":""}
头:   Referer: https://music.163.com/  + application/x-www-form-urlencoded
响应: lrc.lyric（原文） + tlyric.lyric（译文，可能为空）；code=200
```

## QQ 音乐

```
GET https://c.y.qq.com/lyric/fcgi-bin/fcg_query_lyric_new.fcg
    ?songmid=<mid>&format=json&g_tk=5381&loginUin=0&hostUin=0
    &inCharset=utf8&outCharset=utf-8&notice=0&platform=yqq&needNewCode=0
头: Referer: https://y.qq.com/portal/player.html
```

- `retcode == 0`；`lyric` 是 **base64 的 LRC**；`trans`（可选）也是 base64 的译文 LRC。
- songmid 是纯 mid（复合 id 取 `#` 前的部分）；传错 mid ⇒ `retcode:1101`。
- 注意判 `retcode == 0` 时别用 `x or -1` 的写法（0 是假值会误判成 -1）。

## 酷狗

两步（都要 hash）：

```
① GET https://krcs.kugou.com/search?ver=1&man=yes&client=mobi&keyword=<歌名 - 歌手>&duration=<秒>&hash=<hash>
   ⇒ candidates[]，取第一个的 id / accesskey
② GET https://lyrics.kugou.com/download?ver=1&client=pc&id=<id>&accesskey=<key>&fmt=lrc&charset=utf8
   ⇒ status == 200，content 是 base64，解码即 LRC（自带 BOM；长度 ≤ 16 视为无歌词）
```

- `keyword` 与 `duration` 越全越准；只给 hash 也能搜，但可能命中偏差。
- 下发的 LRC 自带 BOM 与 UTF-8 ⇒ 原样落盘。

## 酷我

```
明文参数: user=12345,web,web,web&requester=localhost&req=1&rid=MUSIC_<rid>
加密:     base64( 逐字节 XOR(utf8(明文), "yeelion") )，'+' 进 URL 前转义成 %2B
请求:     GET http://newlyric.kuwo.cn/newlyric.lrc?<密文>
头:       Referer: http://www.kuwo.cn/   （必须；否则回 15 字节 "TP=DENY REQUEST"，HTTP 仍是 200）
```

响应形态：

```
tp=content\r\npath=...\r\nscore=...\r\n\r\n + zlib( gb18030 的 LRC 文本 )
```

- 头体分隔 `\r\n\r\n`（兼容 `\n\n`）；校验首行是 `tp=content`（`TP=DENY REQUEST` / `TP=ERROR REQUEST` 都当失败）。
- 压缩体是标准 zlib（`78 9C` 开头）⇒ 用 zlib 解；正文按 **gb18030** 解码（不是 UTF-8）。
- 译文行与原文用**同一时间戳**混排（原文行后紧跟一行同时间戳译文）⇒ `orig/trans` 模式按「同时间戳后一行是译文」过滤。
- 不加 `&lrcx=1` 拿到的就是标准 LRC（`lrcx=1` 才是逐字时间轴打包体，本 skill 暂不做逐字）。

## 音乐库（yinyueku.cn）

```
POST http://yinyueku.cn/api.php
form: types=lyric&id=<lyric_id>&source=<source>&song=<id>&sign=<sign>
响应: {"lyric": "...LRC...", "tlyric": "...译文..."}
```

- 参数取复合 id 的前四段（`source#id#sign#lyric_id[#pic_id]`）；`lyric_id` 为空时用 `id`。
- 形态与网易一致（译文独立一份）⇒ 复用同一套合并逻辑，落盘 BOM + CRLF。
- 响应中文是 `\uXXXX` 转义（PHP json_encode），按标准 JSON 解析即可。
