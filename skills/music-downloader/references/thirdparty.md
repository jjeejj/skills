# 第三方聚合接口（无损兜底）

实现：`scripts/md_providers.py` 里的 `_netease_thirdparty` / `_qq_thirdparty` / `_kugou_baka` / `_kuwo_thirdparty`

**为什么需要**：官方接口未登录/未开会员时基本拿不到无损——

| 音源 | 官方未登录能力 | 无损从哪来 |
|---|---|---|
| 网易 weapi | 只给 320k mp3；付费/原唱连 mp3 都不给（`url=null`） | 第三方聚合 |
| QQ musicu | F000（flac）purl 为空，逐级回落到 M800/M500 | 第三方聚合（目前多半失效） |
| 酷狗 trackercdn | 免费曲直接给 flac；付费曲 `status=2` | 免费曲不需要；付费曲走 baka meting |
| 酷我 convert_url_with_sign | 多数歌给 flac（tianbao 源）；VIP 歌特定源给整首 | 官方已够，第三方仅兜底 |

## 各接口（URL 配方与解析）

### 网易

1. `https://music.qinglvai.top/api/index.php?route=/music/url&id=<songid>&level=<lv>&use=play&source=netease`
   - `lv` 从高到低：`jymaster` → `hires` → `lossless` → `exhigh` → `standard`（**字符串**，不是 999，用 999 会回 `40012 当前音源不支持所选音质`）
   - 响应：`{"code":0,"data":{"song":{"url":"…flac","size":…}}}`；`code=42903` = 游客每日 3 首用尽（记下并停用）；其他 code = 换下一档
   - **2026-12-27 实测：该站返回空 body（不可用）**，脚本会短路跳过
2. `https://musicapi.haitangw.net/music/wy.php?id=<songid>&level=jymaster&type=json` → `data.url`（**会降档**，ext 必须按直链后缀填）

### QQ

1. `https://api.vkeys.cn/music/tencent/song/link?mid=<mid>&quality=<q>`，`q`: 14 臻品母带 / 13 全景声 / 12 杜比 / 11 Hi-Res / 10 SQ无损 / 9 HQ增强 → `data.url`
   - **2026-12-27 实测：11 返回的链接下载 404（`retcode -46628 file not exist`），10/9 回 `110001 cookie异常：账号被风控`**
2. `https://api.baka.plus/meting/?server=tencent&type=url&id=<mid>&br=999000`（只读 302 Location）—— 实测 503

### 酷狗

- `https://api.baka.plus/meting/?server=kugou&type=url&id=<hash>&br=<2000|999000>`，只读 302 Location；`br` 逐个试（2000 可能 502）—— 实测 503

### 酷我

- `http://music.nxinxz.com/kw.php?id=<rid>&level=lossless&type=json`
- `https://musicapi.haitangw.net/music/kw.php?id=<rid>&level=lossless&type=json`
- 都取 `data.url`，并要过 `_link_ok`（nxinxz 对部分歌回 `.aac`/短音频，不收）

## 通用规则

- **302 通路只读 `Location`**：别跟随重定向，否则会把整首 flac 拉进内存；没拿到 Location 就认输（有的实例回 502 或 `{"code":201}`，此时应返回空而不是把接口地址当直链）。
- 有的实例直接回 `{"url":"…"}`（不 302）⇒ body 以 `{` 开头才按 JSON 解析。
- **ext 一律按直链后缀如实回填**（不信接口自报的档位文案，降档很常见）。
- 体积：接口自报优先；没自报用 HEAD（再退 Range）探。
