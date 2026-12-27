# QQ 音乐（musicu.fcg）

实现：`scripts/md_providers.py`（`search_qq` / `resolve_qq` / `_qq_vkey` / `_qq_thirdparty`）+ `scripts/md_crypto.py`（`qq_qimei_*`）

## 关键结论（2026-12-27 实测更新，优先看这条）

| 请求 | 是否带 `QIMEI36` | 结果 |
|---|---|---|
| 搜索 `DoSearchForQQMusicMobile`（ct=11） | **带** | 偶尔空壳（公开兜底值被短时限流）⇒ 4 次指数退避重试；**不带 = 只回 2.2KB 空壳、0 条** |
| 取直链 `UrlGetVkey`（ct=19） | **不能带** | 带兜底值被判 `104009 invalidq`、purl 为空；**不带 QIMEI36 反而稳定返回 purl** ✓ |

> `comm` 默认对两者都带 QIMEI36；在本机实测 vkey 会被 `invalidq` 拒，去掉后即通（保留注册实现，但 vkey 走 `with_qimei=False`）。

## QIMEI36 注册（设备指纹）

- 端点 `POST https://api.tencentmusic.com/tme/trpc/proxy`，头部：`method: GetQimei`、`service: trpc.tme_datasvr.qimeiproxy.QimeiProxy`、`appid: qimei_qq_android`、`sign: md5(appid + "qimei_qq_androidpzAuCmaFAaFaHrdakPjLIEqKrGnSOOvH" + ts)`。
- 报文：`key=base64(RSA_PKCS1v15(crypt_key))`、`params=base64(AES-128-CBC(key=crypt_key, iv=crypt_key, PKCS7, 设备指纹 JSON))`、`sign=md5(key+params+ts*1000+nonce+SECRET+extra)`，`SECRET="ZdJqM15EeO2zWc08"`，`APP_KEY="0AND0HD6FE4HY80F"`。
- 响应是**双重编码 JSON**（外层 `data` 是字符串，再解一次才有 `q36`）。
- **实测服务端回 `{"code":-30000,"msg":"接口鉴权失败"}`** ⇒ 注册代码保留但必失败，回落公开兜底值 `6c9d3cd110abca9b16311cee10001e717614`。该值多人共用 ⇒ 会被短时限流（搜索空壳），所以搜索必须重试。

## 搜索

`POST https://u.y.qq.com/cgi-bin/musicu.fcg`，头：`Referer: https://y.qq.com/`、`Origin: https://y.qq.com`、`Content-Type: application/json`。

```json
{"comm": {"ct": 11, "cv": 13020508, "v": 13020508, "QIMEI36": "<q36>", "tmeAppID": "qqmusic",
          "format": "json", "inCharset": "-utf-8", "outCharset": "-utf-8", "uid": "3931641530"},
 "music.search.SearchCgiService.DoSearchForQQMusicMobile": {
   "module": "music.search.SearchCgiService", "method": "DoSearchForQQMusicMobile",
   "param": {"searchid": "<随机装饰>", "query": "晴天", "search_type": 0, "num_per_page": 5,
             "page_num": 1, "highlight": 1, "grp": 1}}}
```

结果：`["music.search.SearchCgiService.DoSearchForQQMusicMobile"]["data"]["body"]["item_song"][]`。
- `mid` = 歌曲 mid（**不是** file.media_mid、不是专辑 mid）。
- 歌手 `singer[].name`；专辑 `album.name` / `album.mid`（封面 = `https://y.gtimg.cn/music/photo_new/T002R500x500M000<albummid>.jpg`）；时长 `interval` 秒。
- 档位（高→低）：`F000 flac / size_flac`、`A000 ape / size_ape`、`M800 mp3 / size_320mp3`、`O600 ogg / size_192ogg`、`M500 mp3 / size_128mp3`。
- `pay.pay_down != 0` ⇒ 付费曲、不给体积（列表留空 = 下不了）。

**复合 id**：`<songmid>#<前缀>`（如 `0039MnYb0qxYhV#F000`）；没带 `#` 或前缀为空按 `M500`。

## 取直链 vkey

同端点，`comm.ct = 19`（**不带 QIMEI36**），param：

```json
{"guid": "1000000000", "songmid": ["<mid>"], "songtype": [0], "uin": "0",
 "loginflag": 1, "platform": "20", "filename": ["M800<mid>.mp3"]}
```

- 直链 = `data.sip[0] + data.midurlinfo[0].purl`；`purl` 空 = 该档拿不到。
- 免登录：`F000/A000` 的 purl 基本为空，`M800`（320k mp3）正常回链 ⇒ 逐级回落 `want → M800 → M500`。
- `filename` 格式：`<前缀><mid>.<flac|ape|ogg|mp3>`。

## 无损/第三方兜底（best 质量、官方失败时）

1. `api.vkeys.cn/music/tencent/song/link?mid=<mid>&quality=<n>`，quality 14=臻品母带 / 13=全景声 / 12=杜比 / 11=Hi-Res / 10=SQ无损 / 9=HQ增强，取 `data.url`。**实测 2026-12-27：11 返回的 http://ws.stream.qqmusic.qq.com 链接 404（file not exist, retcode -46628）**，10/9 回 `110001 cookie异常：账号被风控` ⇒ 大概率不可用。
2. `api.baka.plus/meting/?server=tencent&type=url&id=<mid>&br=999000`（只读 302 Location，别跟随下载）。**实测 503 Temporarily unavailable**。

⇒ 当前 QQ 实际可用链路基本只有「官方 vkey M800/M500」。失败就换其它音源（酷我/酷狗/网易）。

## 已验证命令

```bash
python3 scripts/musicdl.py download "晴天 Lucky小爱" -s qq -o /tmp/md-out
python3 scripts/musicdl.py url qq "0042rlGx2WHBrG#F000" --quality high
```
