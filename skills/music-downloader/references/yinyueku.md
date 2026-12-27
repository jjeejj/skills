# 音乐库聚合站（yinyueku.cn）

实现：`scripts/md_providers.py`（`search_yinyueku` / `resolve_yinyueku`）

> 站点是 MKOnlinePlayer 搭的聚合播放器，后端 `api.php` 自己聚合多家音源（响应里带 `source`：`netease` / `tencent` / `kugou` …）。**免登录、免签名、免设备指纹**，但**必须用 `http://`**（https 连不上）。

## 接口（POST form，`Content-Type: application/x-www-form-urlencoded`）

| 用途 | 表单字段 | 响应 |
|---|---|---|
| 搜索 | `types=search&count=<N>&pages=1&name=<关键词>` | 顶层就是**数组** `[{id, name, artist:[...], album, pic_id, url_id, lyric_id, source, sign}, ...]` |
| 取直链 | `types=url&id=<id>&source=<source>&sign=<sign>` | `{"url": "https://…"}`（极少数直接回裸链接） |
| 歌词 | `types=lyric&id=<lyric_id>&source=<source>&song=<id>&sign=<sign>` | `{"lyric": "...", "tlyric": "..."}` |
| 封面 | `types=pic&id=<pic_id>&source=<source>&song=<id>&sign=<sign>` | `{"url": "https://…jpg"}`（可改 `?param=500y500`） |

- `sign` **必须原样**用（服务端签的令牌，改一个字符取不到链）。
- 搜索**不给时长/体积/档位**：`ext` 取直链后缀，`size` 用 HEAD/Range 探。
- 直链是音乐库平台自己的 CDN 链（带时效签名）⇒ 现取现用。

## 复合 id

`<source>#<id>#<sign>#<lyric_id>[#<pic_id>]`（各段不含 `#`，拼文件名安全）。

## 已验证命令

```bash
python3 scripts/musicdl.py download "晴天" -s yinyueku -o /tmp/md-out
```
