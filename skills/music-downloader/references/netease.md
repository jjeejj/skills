# 网易云音乐（weapi）

实现：`scripts/md_providers.py`（`search_netease` / `resolve_netease`）+ `scripts/md_crypto.py`（`netease_*`）

## 加密算法（weapi）

```
明文 JSON
  → ① base64( AES-128-CBC(明文, KEY_ONE, IV) )            ← PKCS7 填充，IV 固定
  → ② base64( AES-128-CBC(①的结果, KEY_TWO, IV) )          = params
密钥：
  → RSA( KEY_TWO ) = pow(反转(KEY_TWO) 当大整数, 65537, MODULUS)  → 左补零到 256 hex = encSecKey
form 体：
  params=<urlencode 过的 params，+ → %2B，/ → %2F，= → %3D>&encSecKey=<encSecKey>
```

常量（公开值，来自官方客户端）：

| 名称 | 值 |
|---|---|
| IV | `0102030405060708` |
| KEY_ONE | `0CoJUm6Qyw8W8jud` |
| KEY_TWO | `xYz9Kq2LmN8pR4sT`（官方每请求随机；固定也成立，服务端只要求 encSecKey 能解出实际用的密钥） |
| e | 65537 |
| MODULUS | `e0b509f6259df8642dbc35662901477df22677ec152b5ff68ace615bb7b725152b3ab17a876aea8a5aa76d2e417629ec4ee341f56135fccf695280104e0312ecbda92557c93870114af6c9d05c4f7f0c3685b7a46bee255932575cce10b424d813cfe4875d3e82047b97ddef52741d546b8e289dc6935b3ece0462db0a22b8e7` |

注意：
- RSA 的输入是**先把字符串整体反转**，再当大整数（`int.from_bytes(key[::-1])`），不是反转字节。
- `+` 不转义成 `%2B` 时服务端把 `+` 当空格读 ⇒ 解密失败，响应 0 字节、不报错（最容易被误判成接口挂了）。
- 金标（`tests/selftest.py` 已锁）：明文 `{"a":1}` → `params=YAwRl+G2bY1p+OPVaNP5X8s9Uhpi3XTuYj7MQLpJqic=`。

## 接口

请求头必须带 `Referer: https://music.163.com/`，`Content-Type: application/x-www-form-urlencoded`。

| 用途 | 方法与路径 | 明文 payload | 说明 |
|---|---|---|---|
| 搜索 | `POST /weapi/search/get?csrf_token=` | `{"s":"晴天","type":"1","limit":"5","offset":"0"}` | **老路径**。新版 `/weapi/cloudsearch/get/web` 对本客户端回 50000005（别换） |
| 批量取体积/直链 | `POST /weapi/song/enhance/player/url/v1?csrf_token=` | `{"ids":"[id1,id2]","level":"exhigh","encodeType":"mp3"}` | 顺序不保证 ⇒ 必须按 `data[].id` 归位；`size>0` 即可下 |
| 封面 | `GET /api/v3/song/detail?c=[{"id":1},{"id":2}]` | 免加密 | 取 `songs[].al.picUrl`，拼 `?param=500y500` 换 500 档（原图常 1.9MB） |

## 口径与坑（实测）

1. **未登录拿不到 flac**：`lossless` 会被降级成 320k mp3（br 仍 320000）⇒ 官方统一按 `exhigh` 请求。
2. **付费/原唱曲**：`data[].url = null`（如周杰伦《晴天》原唱）⇒ 该行不显示体积 = 下不了。
3. **无损走第三方**（见 `thirdparty.md`）：`music.qinglvai.top`（字符串档位 `jymaster/hires/lossless/exhigh/standard`，游客每日 3 首）→ `musicapi.haitangw.net/music/wy.php`（会降档，ext 按直链后缀如实回填）。
4. 搜索响应歌手字段 `artists[]`（老）/ `ar[]`（新）、专辑 `album{}` / `al{}`、时长 `duration` / `dt`（毫秒）都要兼容。

## 已验证命令

```bash
python3 scripts/musicdl.py download "晴天 Lucky小爱" -s netease -o /tmp/md-out
python3 scripts/musicdl.py url netease 3465688742
```
