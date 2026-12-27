---
name: music-downloader
description: 多平台音乐搜索与下载（网易云 / QQ音乐 / 酷狗 / 酷我 / 音乐库 / MV）。把各平台签名加密算法（网易 weapi、QQ QIMEI36+vkey、酷狗 CDN key、酷我 DES 变体、音乐库聚合）抽离成纯 Python 标准库脚本，供 AI 直接调用：按歌名/歌手搜索、解析直链、下载音频（支持断点续传、无损优先）、取歌词 LRC（双语合并）、搜索下载 MV 音乐视频（网易/QQ/酷狗）。当用户说“帮我下载某首歌/下歌/找歌并下载/搜歌/下载音乐/网易云下载/QQ音乐下载/酷狗下载/酷我下载/无损音乐/找歌词/下载歌词/下载MV/下载音乐视频”，或给出歌手+歌名要求保存音频/MV/歌词时使用。Triggers: download music, download song, download MV, music video, download lyrics, LRC lyrics, 音乐下载, 下歌, 搜歌下载, 下载歌词, 下载MV.
license: MIT
metadata:
  version: v1.0.1
  author: jjeejj
---

# 音乐下载器（music-downloader）

内置各平台签名加密算法与歌词 / MV 接口，纯 Python 3 标准库（**零第三方依赖**），能直接 `python3` 跑。

## Installation

```bash
npx skills add jjeejj/skills --skill music-downloader
# 或完整仓库地址
npx skills add https://github.com/jjeejj/skills --skill music-downloader
```

脚本位于本 skill 目录的 `scripts/` 下（下文用 `<skill-directory>` 代指 skill 根目录，`$S=<skill-directory>/scripts`）。

| 文件 | 内容 |
|---|---|
| `musicdl.py` | CLI 入口：`search` / `download` / `url` / `sources` |
| `md_crypto.py` | 加密原语：AES-128-CBC、网易 weapi、QQ QIMEI36 注册报文、酷我 DES 变体、酷狗 CDN key |
| `md_providers.py` | 五个音源的搜索 / 取直链（含第三方无损兜底链路） |
| `md_lyrics.py` | 五平台歌词（LRC）拉取 + 译文合并 / 模式过滤 |
| `md_mv.py` | 三平台 MV（音乐视频）搜索 / 取直链（netease / qq / kugou） |
| `md_http.py` | urllib HTTP（关 SSL 校验、重定向控制、Range 探测、断点续传下载） |
| `tests/selftest.py`（skill 根目录下） | 离线金标回归（91 项，验证加密算法、歌词处理、MV 逻辑、解析工具纯函数） |

## 什么时候用

- 用户说“下载《晴天》周杰伦”“帮我找一首 XXX 下载下来”“这首歌下不了帮我换个源” → 走 `download`。
- 用户只想找找看有没有某首歌 / 看音质体积 → 走 `search`。
- 用户给了某平台 id 或要换源重试 → `url` / `--pick`。
- 用户要歌词（LRC）/ 下载时顺带存歌词 → `lyric` 子命令 / `download --lyric`。
- 用户要 MV（音乐视频）/ 下载 MV → `mv search` / `mv download` / `mv url`。

## 用法

```bash
S=<skill-directory>/scripts

# 直接下载（自动多源搜索 → 打分排序 → 逐个尝试 → 第一个可下的成功即止）
python3 $S/musicdl.py download "晴天 周杰伦" -o ~/Music

# 只看结果不下载（--json 输出给程序/AI 解析）
python3 $S/musicdl.py search "晴天 周杰伦" -n 5
python3 $S/musicdl.py search "晴天 周杰伦" -s kuwo,netease --json

# 指定候选（序号 1-based，或完整 id）
python3 $S/musicdl.py download "晴天 周杰伦" --pick kuwo:1 -o ~/Music
python3 $S/musicdl.py download "晴天 周杰伦" --pick netease:3465688742 -o ~/Music

# 只取直链
python3 $S/musicdl.py url kuwo 228908 --quality high

# 歌词：下载时顺带存同名 .lrc（--lyric-mode both|orig|trans，默认双语合并）
python3 $S/musicdl.py download "晴天 周杰伦" --lyric -o ~/Music

# 歌词：单独取（默认打印到 stdout；-o 写文件）
python3 $S/musicdl.py lyric kuwo 661517307
python3 $S/musicdl.py lyric kuwo 661517307 -o ~/Music/晴天.lrc
python3 $S/musicdl.py lyric kugou 857879479e698d729640a5716dc3e56f --name 晴天 --artist 蓝心羽 --duration 176
python3 $S/musicdl.py lyric qq "0042rlGx2WHBrG#F000" --mode orig

# MV（音乐视频）：三源 netease / qq / kugou；--quality best|1080|720|480（默认 best，按档位降级）
python3 $S/musicdl.py mv search "晴天 周杰伦" -n 5
python3 $S/musicdl.py mv download "晴天 周杰伦" --quality 720 -o ~/Music
python3 $S/musicdl.py mv download "晴天 周杰伦" --pick qq:1 -o ~/Music --json
python3 $S/musicdl.py mv url kugou 3b1f32c55f9774501794213c09168a18 --quality 480
```

### 参数

| 参数 | 说明 |
|---|---|
| `-s/--sources` | 逗号分隔：`netease,qq,kugou,kuwo,yinyueku`（默认 `netease,qq,kugou,kuwo`） |
| `-n/--limit` | 每个音源取多少条（默认 5） |
| `-o/--out` | 输出目录（默认 `~/Music`） |
| `--quality` | `best`（默认，优先无损 flac/ape，含第三方聚合，失败回落平台最高可用）/ `high`（跳过第三方，直接取平台 320k mp3，体积小、更稳）/ `any`（同 `high` 取链路径，旧参数兼容） |
| `--pick SRC:IDX` | 指定候选：`kuwo:1`（序号）或 `netease:<id>` |
| `--tries` | 自动模式最多尝试几个候选（歌曲默认 3；`mv download` 默认 5，并在 `--quality best` 时按文件体积优先选最高清源） |
| `--lyric` | 下载成功后顺带取歌词存同名 `.lrc`（`download` 用） |
| `--lyric-mode` | `both`（默认，双语合并）/ `orig`（只要原文）/ `trans`（只要译文） |
| `--json` | 机器可读输出（`download` 成功时打印一行 JSON：`ok/path/bytes/ext/source/name/artist/note`，带 `--lyric` 时多 `lyric` 路径） |

输出文件命名：`<歌名> - <歌手>.<实际后缀>`（非法字符替换为 `_`）。下载先写 `<文件>.part`，成功后才改名为正式文件；中断后重跑自动 Range 续传，目标大小对不上会丢弃重下（不会把旧文件/异源同名文件续成坏文件）。

## 标准工作流（给 AI）

1. **用户明确要下载某首歌**：先直接跑
   `python3 $S/musicdl.py download "<歌名 歌手>" --json -o ~/Music`（超时给足：单源偶发重试，整个命令可能跑 5–20s）。
2. 成功：从其 JSON 拿到 `path/bytes/ext/note`，告诉用户保存路径、格式、大小、来源。
3. 失败（所有候选都拿不到直链）：改跑 `search` 看各源候选；如果用户没指定版本，挑匹配度最高的候选向用户确认；确认后用 `--pick` 下载，或换 `-s` 换源再试。
4. 用户只要“搜一下”而不是下载：`search` 后列出 `[source:序号] 歌名 - 歌手 | 专辑 | 时长 | 格式 大小`，不要擅自下载。

**选歌技巧**
- 关键词把歌手一起写上命中率最高（`"晴天 周杰伦"`）；同名翻唱多，`--pick` 能精确指定。
- 得分规则（`rank_score`）：关键词全 token 命中才入候选；歌名/歌手命中加分；“翻唱/原唱/cover/DJ/Live/女声版/伴奏”等版本词自动降权；有体积（可下）加分。
- 自动模式按得分 → 音源优先级 `netease > qq > kugou > kuwo > yinyueku` 排；候选逐个试，第一个成功的即返回。
- `--quality best` 对酷我 VIP 歌可能下到 50MB+ 的真无损 flac；用户想要快/小文件用 `--quality high`（320k mp3）；QQ 官方未登录基本只给 320k mp3。

## 各音源要点（速查，细节见 `references/`）

| 音源 | 搜索 | 取直链 | 现状（2026-12-27 实测） |
|---|---|---|---|
| `netease` | weapi（两轮 AES + RSA），批量接口补体积/封面 | 官方 `exhigh` 320k mp3；`best` 先试第三方无损（qinglvai→haitangw） | ✅ 可用（qinglvai 站当前挂，回落 haitangw/官方 mp3） |
| `qq` | `musicu.fcg` + `QIMEI36`（搜索**必须**带，兜底值会限流 ⇒ 4 次退避重试） | `UrlGetVkey`（**不带** QIMEI36 才通）→ `F000→M800→M500`；第三方 vkeys/baka 基本失效 | ✅ 可用（官方 320k mp3，偶尔需重试） |
| `kugou` | `mobilecdn`（关 SSL 校验）+ `song_search_v2` 补 Res 母带 + 封面 | `key=md5(hash+"kgcloudv2")` → `mp3Url[0]`；付费曲兜底 baka meting | ✅ 免费曲直出 flac；付费曲一般下不了 |
| `kuwo` | 官方搜索，`MINFO` 解析档位（脏尺寸要容忍） | `convert_url_with_sign`（4 个 client source）+ 旧 DES 兜底 + 第三方 | ✅ 可用，多数歌能出 flac（VIP 歌也能整首） |
| `yinyueku` | `api.php` POST，聚合多家（source=netease/tencent/…） | `types=url` 复合 id `source#id#sign#lyric_id[#pic_id]` | ✅ 可用（仅 http；搜索慢 ~2s） |

需要排查/改算法时读对应文件：
`references/netease.md`、`references/qq.md`、`references/kugou.md`、`references/kuwo.md`、`references/yinyueku.md`、`references/thirdparty.md`、`references/lyrics.md`、`references/mv.md`。

## 歌词（LRC）

| 音源 | 取法 | 形态 |
|---|---|---|
| `netease` | `POST weapi/song/lyric`（`lrc.lyric` + `tlyric.lyric`） | 译文独立一份 ⇒ 按时间戳并；落盘 BOM + CRLF |
| `qq` | `GET c.y.qq.com/.../fcg_query_lyric_new.fcg`（需 `Referer`，`lyric`/`trans` 是 base64） | 同上网易口径（译文存在才并） |
| `kugou` | `krcs.kugou.com/search` 找候选（hash + 歌名 - 歌手 + 时长）→ `lyrics.kugou.com/download?fmt=lrc`（base64） | 原样（自带 BOM） |
| `kuwo` | `GET newlyric.kuwo.cn/newlyric.lrc?<base64(XOR(明文,"yeelion"))>` | 响应 = `tp=content` 头 + zlib(gb18030)；译文行与原文同时间戳混排 |
| `yinyueku` | `POST api.php types=lyric`（`lyric` + `tlyric`） | 同网易口径（复合 id 取 source/id/sign/lyric_id） |

- `--mode orig/trans` 对混排形态（酷我/酷狗）按「同时间戳后一行是译文」过滤；对网易/QQ/音乐库按 `tlyric` 拆分。
- 纯音乐/无版权 ⇒ 返回空，`--lyric` 只是不写 `.lrc`，不影响音频下载。

## MV（音乐视频）

三源：`netease`、`qq`、`kugou`（全部免登录；**酷我 MV 未做**——www API 反爬，暂缓）。

| 音源 | 搜索 | 取直链 | 实测要点 |
|---|---|---|---|
| `netease` | `weapi/search/get` `type=1004` → `result.mvs[]` | `GET /api/song/enhance/play/mv/url?id=<mvid>&r=<1080\|720\|480\|240>` | `r` = 实际高度（实测 480→854x480 / 720→1280x720 / 1080→1920x1080），但取决于该 MV 实际提供（《孤勇者》所有 r 都只回 240P）；签名 `expi=3600`（1h） |
| `qq` | `c.y.qq.com/soso/.../client_search_cp?t=12`（免 QIMEI36）→ `mv.vid` | `musicu.fcg` `music.stream.MvUrlProxy` / `GetMvUrls`（ct=24，不带 QIMEI36）→ `data[vid].mp4[]` 取 `code==0` 的 `freeflow_url[0]` | `format=264`（H.264，默认）/`265`（H.265）；未登录 3 档实测 = 360P / 480P / 720P（1080P 档 `code=1000` 需登录）；`best/1080/720`→最大档(720P)，`480`→中档；`expire=86400`。**别用 `MvModule.mv_url`（500003/860100005）** |
| `kugou` | `mobilecdn.kugou.com/api/v3/search/mv`（关 SSL 校验）→ `info[].hash` | `trackermv.kugou.com/interface/index?cmd=100&hash=<H>&key=md5(H+"kugoumvcloud")&ext=mp4` → `mvdata.{rq,sq,hd,sd}.downurl` | 盐是 `kugoumvcloud`（不是 `kgcloudv2`）；实测分辨率 `sd=768x432 / hd=960x540 / sq=1280x720 / rq=1920x1080`；`best`→rq、`1080`→rq、`720`→sq、`480`→sd；兜底 `cmd=4` 给 mkv |

- 下载：输出 `<标题> - <歌手>（MV）.<ext>`（ext 按直链后缀 mp4/mkv）；`md_http.download` 流式 + 断点续传；`verify_video()` 验魔数（mp4 `ftyp` / mkv `1A45DFA3` / flv），不是视频就删掉换候选。
- 直链有时效（网易 1h / QQ 24h / 酷狗当天）⇒ 失败重试要重新 resolve；MV 文件大（实测 1080P 档 80–140MB，480P 档 10–25MB），带宽紧用 `--quality 480`。
- **选源与画质**：`--quality best`（默认）会先给候选（最多 `--tries`=5 个）取链，**按文件体积挑最大的**；实测同一支歌不同源差距很大（《孤勇者》：网易只有 240P/18MB，酷狗 rq 是 1080P/141MB），所以 `best` 实际会落到 1080P 源。
- **水印（无法通过换档/换源去掉）**：三个平台的公开 MV 流都是平台烧录水印 —— QQ音乐（右上）、网易云音乐（左上）、酷狗音乐（右上），且多数内嵌字幕；实测 1080P 档同样带水印。这是平台侧行为，免费接口拿不到无水印版。
- 实测样例（2026-12-27）：`晴天 周杰伦` → QQ vid `w0026q7f01a`、酷狗 hash `3b1f32c55f9774501794213c09168a18`；三源下载均通过（含魔数校验）。

## 故障排查

| 现象 | 处理 |
|---|---|
| 某源返回 0 条 | 搜索已内置重试；仍为空则换源（QQ/网易偶发限流） |
| `取直链失败` | 付费/版权限制。换候选（`search` → `--pick`）或换源；`--quality high` 有时比 `best` 更易成功 |
| `下载失败: HTTP 404` | 直链过期/第三方给了死链（QQ vkeys 常见）→ 换候选 |
| 下载很慢/文件很大 | 用 `--quality high` 降到 320k mp3，或换 kugou/qq 源 |
| 歌词没保存 | 该曲无歌词/纯音乐，或酷狗缺 `--name/--artist/--duration`（`--lyric` 会自动带上）；可单独 `lyric` 子命令复查 |
| MV 取链失败 / 只有低档 | 高清晰度可能未开放（`code != 0` 的档位会跳过）；`--quality 480/720` 更稳；网易签名 1h 过期，重跑即可 |
| MV 下载后不是视频 | `verify_video` 已兜底（删文件换候选）；仍失败可 `mv url` 看直链后用 `Range` 手探 |
| 想确认算法/歌词/MV 逻辑没被改坏 | `python3 <skill-directory>/tests/selftest.py`（应 91 通过 0 失败） |

## 注意

- 仅用于个人学习、试听与已购内容备份；下载内容版权归各平台与权利人所有，请遵守平台服务条款。
- 本 skill 以 MIT 许可发布。直链有实效性、平台接口可能随时变化。
