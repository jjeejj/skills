# MV（音乐视频）：三平台搜索 / 取直链

实现：`scripts/md_mv.py`（`search_*` / `resolve_*` / `verify_video`）+ `musicdl.py mv ...`

> MV 接口为本 skill 独立实现（2026-12-27 实测可用）。
> 三个源：**netease / qq / kugou**（全部免登录）。**酷我 MV 未做**：其 www API 有反爬（不带签名回 `The request is illegal!`）。

## 网易云

**搜索**（weapi，复用 `md_crypto.netease_weapi_body`）：

```
POST https://music.163.com/weapi/search/get?csrf_token=
明文: {"s":"晴天 周杰伦","type":"1004","limit":"5","offset":"0"}
```

- `type=1004` 才是 MV（`/weapi/cloudsearch/get/web` 对本客户端回 50000005，别用）。
- `result.mvs[]`：`id`、`name`、`artistName`、`cover`、`duration`(毫秒)、`playCount`。

**取直链**：

```
GET https://music.163.com/api/song/enhance/play/mv/url?id=<mvid>&r=<1080|720|480|240>
头: Referer: https://music.163.com/
响应: {"code":200,"data":{"url":"http://vodkgeyttp8.vod.126.net/....mp4?wsSecret=..&wsTime=..","size":..,"r":720,"expi":3600}}
```

- 链接带 `wsSecret/wsTime` 签名，**`expi=3600`（1 小时）** ⇒ 现取现下，下载失败要重新取链。
- 质量档位 `r`：`best` 顺序 `1080 → 720 → 480 → 240`；指定档失败/不可用会向下回落。
- 实测同一 mv 不同档 size 不单调（与编码有关），以 `data.size` 为准。

## QQ 音乐

**搜索**（老 soso 接口，免 QIMEI36，可绕开 `musicu` 搜索限流）：

```
GET https://c.y.qq.com/soso/fcgi-bin/client_search_cp?p=1&n=5&w=<kw>&format=json&cr=1&new_json=1&t=12
头: Referer: https://y.qq.com/
```

- `t=12` = MV；`data.mv.list[]`：`mv_id`（数字）、`v_id`（视频 vid，取链用它）、`mv_name`、`mv_pic_url`、`duration`(秒)、`singer_name`、`pay`/`notplay`。
- 也可以从歌曲搜索（`t=0`）的 `data.song.list[].mv.vid` 顺带拿 vid。

**取直链**（`musicu.fcg`）：

```
POST https://u.y.qq.com/cgi-bin/musicu.fcg
头: Referer: https://y.qq.com/  Origin: https://y.qq.com  Content-Type: application/json
body:
{"comm": {"ct": 24, "cv": 13020508, "v": 13020508, "uid": "3931641530", "format": "json", "tmeAppID": "qqmusic"},
 "music.stream.MvUrlProxy.GetMvUrls": {
   "module": "music.stream.MvUrlProxy", "method": "GetMvUrls",
   "param": {"vids": ["<vid>"], "request_type": 10003, "guid": "1000000000", "videoformat": 1,
             "format": 264, "dolby": 1, "use_new_domain": 1, "use_ipv6": 1}}}
```

- **模块名必须是 `music.stream.MvUrlProxy` / `GetMvUrls`**（旧别名 `gosrf.Stream.MvUrlProxy` 也可）。
  写成 `MvModule.mv_url` 会回 `code 500003 / subcode 860100005`（模块被识别但取不到，容易误判成"没权限"）。
- `comm` 里 **ct=24 且不带 QIMEI36**（带了兜底值可能被判 invalidq）。
- 响应 `["music.stream.MvUrlProxy.GetMvUrls"].data[vid].mp4[]`，每条：
  `{format, fileSize, code, vkey, expire(86400), url[], freeflow_url[], comm_url[]}`
  - **`code == 0` 且 `freeflow_url` 非空**才可用 → 取 `freeflow_url[0]`（含 vkey 路径，http/https 双域名）。
  - `format: 264` = H.264（兼容好，默认）；`format: 265` = H.265（体积小约 5–15%，播放器需 HEVC）。
  - 实测 周杰伦《晴天》vid `w0026q7f01a`：264 三档 14.3MB / 28.3MB / 59.6MB；265 三档 14.3MB / 26.6MB / 52.6MB。
  - **响应不返回分辨率**；按体积升序，未登录 3 档实测（《稻香》vid `l0013kgn1be`，ffprobe）：
    `640x360 (11.1MB)` / `848x476 (26.1MB)` / `1280x720 (53.8MB)`；其余条目 `code=1000/2000`（1080P 等需登录/VIP）。
  - `qq_tier_index()`：`best / 1080 / 720` → 最大档（未登录最高 720P），`480` → 中间档（<3 档时取最小）。
- `expire=86400`（24 小时）。

**（可选）MV 元数据**：`video.VideoDataServer` / `get_video_info_batch`，param `{"vidlist":[vid],"required":["vid","type","sid","cover_pic","duration","singers","name",...]}` → `cover_pic` / `duration` / `singers` / `name`。

## 酷狗

**搜索**：

```
GET https://mobilecdn.kugou.com/api/v3/search/mv?format=json&keyword=<kw>&page=1&pagesize=5
```

- ⚠ 该域名证书主机名不匹配 ⇒ 关闭 SSL 校验（`md_http` 默认如此）。
- `data.info[]`：`hash`（MV hash）、`filename`（标题）、`singername`、`duration`(秒)、`imgurl`（封面，`{size}` 换成 `480`）。

**取直链**：

```
GET https://trackermv.kugou.com/interface/index?cmd=100&hash=<H>&key=md5(H+"kugoumvcloud")&ext=mp4
```

- **key 的盐是 `kugoumvcloud`**（音频 CDN 是 `kgcloudv2`，用错回 `Bad key`）；`H` 用大写/小写均可，本地统一 `.upper()` 后算 key（金标：`md5("3B1F32C55F9774501794213C09168A18" + "kugoumvcloud") == c882d47dcd9141f41520a298014aaa75`，`tests/selftest.py` 已锁）。
- 响应 `mvdata.{rq,sq,hd,sd}`：每档 `{downurl, filesize, timelength, bitrate}`。实测（《稻香》，ffprobe 实际分辨率）：
  `sd 768x432 (17.8MB) / hd 960x540 (31.9MB) / sq 1280x720 (59.9MB) / rq 1920x1080 (116.1MB)`。
- `--quality` 映射（`KUGOU_Q_ORDER`）：`best`/`1080` → `rq→sq→hd→sd`；`720` → `sq→hd→sd`；`480` → `sd`。
- **兜底** `cmd=4`：`GET .../index?cmd=4&hash=<H>&key=md5(H+"kgcloud")&ext=mp4` → `{url(.mkv), fileSize, status}`（单条 mkv）。
- 直链带日期目录，当天有效 ⇒ 现取现下。

## 通用注意

- MV 体积大（几十 MB～几百 MB）：`md_http.download` 流式写盘 + Range 断点续传；`download_with_retry` 失败重试一次（续传），失败就换下一候选或重新 resolve（签名可能过期）。
- 下完用 `verify_video()` 验魔数：mp4/mov `offset 4 == "ftyp"`、mkv/webm `1A 45 DF A3`、flv `FLV`；不像视频就删文件换候选（CDN 偶发返回 HTML 错误页）。
- 输出文件名：`<标题> - <歌手>（MV）.<ext>`。
- 版权与体积限制比音频更严；未登录时高清晰度可能只有部分档位可用（`code != 0` 的条目直接跳过）。
- **默认选源策略**：`--quality best` 时，`mv download` 先给候选（最多 `--tries`=5）各取一次直链，按文件体积从大到小排序 —— 同一支歌不同源清晰度差异很大（《孤勇者》：网易 240P/18MB vs 酷狗 1080P/141MB）。
- **水印**：所有平台公开 MV 流都烧录了平台 logo（QQ音乐右上 / 网易云音乐左上 / 酷狗音乐右上）且常带内嵌字幕，实测 1080P 档同样存在，换档/换源无法去除（平台侧行为）。需要无水印只能走官方未加水印的渠道（如官方 B站/YouTube），本 skill 未覆盖。
