# 酷狗音乐（mobilecdn + trackercdn）

实现：`scripts/md_providers.py`（`search_kugou` / `resolve_kugou`）+ `scripts/md_crypto.py`（`kugou_cdn_key`）

**不需要签名、不需要设备注册、不需要账号**；只需要一条 CDN key 约定。

## 搜索（移动端）

```
GET https://mobilecdn.kugou.com/api/v3/search/song?format=json&keyword=<kw>&page=1&pagesize=<N>&showtype=1
```

> ⚠ 该域名证书主机名不匹配（`SSL: no alternative certificate subject name matches target host name`）⇒ 必须关闭 SSL 校验（本 skill 的 `md_http` 默认 `CERT_NONE`）。

响应 `data.info[]` 一次给全三档：

| 档位 | hash 字段 | 体积字段 | 付费判据（三个都需为 0） |
|---|---|---|---|
| flac (SQ) | `sqhash` | `sqfilesize` | `pay_type_sq`, `price_sq`, `sqprivilege` |
| 320k mp3 | `320hash` | `320filesize` | `pay_type_320`, `price_320`, `320privilege` |
| 128k mp3 | `hash` | `filesize` | `pay_type`, `price`, `privilege` |

- 选档：从高到低挑第一个「hash 非空 + 体积 > 0 + 付费项全 0」；三档都不可下 ⇒ id 用 128 的 `hash`、ext/size 留空（列表显示下不了）。
- 其余字段：`songname` / `singername` / `album_name` / `duration`（秒）。
- **`id` 就是音频 hash**，且**大小写敏感**（CDN 用它算 key，别 `lower()`）。

## Res 母带档（Web 搜索补）

```
GET https://songsearch.kugou.com/song_search_v2?format=json&keyword=<kw>&platform=WebFilter&page=1&pagesize=<N>
```

- 移动端接口没有 `ResFileHash`。用 Web 搜索按 hash 对齐：把每个列表项的 `FileHash` / `HQFileHash` / `SQFileHash`（统一**大写**）都映射到 `(ResFileHash, ResFileSize)`。
- **只升级本来可下的行**（ext 非空），且**只在 `ResFileSize > 当前 size` 时**替换：`id = ResFileHash.upper()`、`ext = flac`、`size = ResFileSize`。
- 同一次响应的 `Image`（含 `imge.kugou.com/stdmusic`）可回填封面，`{size}` 换成 `480`。
- 失败静默保持三档（Res/封面绝不影响主结果）。

## 取直链（CDN）

```
key = md5(<hash> + "kgcloudv2")            # hash 原样，大小写敏感
GET https://trackercdn.kugou.com/i/v2/?cdnBackup=1&behavior=download&pid=1&cmd=21&appid=1001&hash=<hash>&key=<key>
```

- `status == 1` 才可用；`status == 2` = 要付费/无权限（原唱付费曲）。
- 直链在 **`mp3Url`**（数组：主链 + 备用 CDN）⇒ 取第一个非空。**没有 `url` 字段**。

金标：`md5("b3a52a7a958bf0aed0ebfba2e9a818b7" + "kgcloudv2") = 424f29553d15bf73b64402eda7c4f7e4`。

## 付费曲兜底（best 质量、官方 CDN 失败时）

`https://api.baka.plus/meting/?server=kugou&type=url&id=<hash>&br=<2000|999000>`，只读 302 Location（不跟随）。
同一 hash：`br=2000` 可能回 502（该档没有），`br=999000` 却正常 ⇒ `["2000", "999000"]` 逐个试。

## 已验证命令

```bash
python3 scripts/musicdl.py download "晴天 蓝心羽" -s kugou -o /tmp/md-out      # → flac 13.66MB
python3 scripts/musicdl.py url kugou 857879479e698d729640a5716dc3e56f
```
