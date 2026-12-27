# 酷我音乐（DES 变体 + convert_url_with_sign）

实现：`scripts/md_providers.py`（`search_kuwo` / `resolve_kuwo` / `_kuwo_signed_url` / `_kuwo_legacy_url`）+ `scripts/md_crypto.py`（`kuwo_encrypt_query`）

## 搜索（官方）

```
GET https://www.kuwo.cn/search/searchMusicBykeyWord
    ?vipver=1&client=kt&ft=music&cluster=0&strategy=2012&encoding=utf8&rformat=json
    &mobi=1&issubtitle=1&show_copyright_off=1&pn=0&rn=<N>&all=<关键词>
```

- 原实现用 `http://`，会 301 到 `https://` ⇒ 直接走 https（`md_http` 也会跟随重定向）。
- 响应 `abslist[]`：`MUSICRID`（去掉 `MUSIC_` 前缀即 id）、`SONGNAME`、`ARTIST`、`ALBUM`、`DURATION`（秒）、`web_albumpic_short`（封面相对路径，把开头 `120/` 换成 `500/`，拼 `https://img2.kuwo.cn/star/albumcover/`）。
- **档位只在 `MINFO` 里解析**（`N_MINFO` 混着 mflac/mgg/zp 等下载不了的档，别用）：
  - `MINFO` 形如 `level:...format:flac,bitrate:2000,size:52.83Mb;...`，按 `;` 分档、`,` 分字段；
  - `size` 有四种脏值：`43.64Mb` / `999.06Kb`（千字节，别当兆）/ `137.6Kb` / `zpMb`（非数字）⇒ **先判是不是纯数字再转**，认不出的档不参与比较；
  - 取**体积最大**的一档的 `format`（转小写）与 `size`（换算字节）。

## 取直链（按优先级）

### ① `convert_url_with_sign`（首选）

```
GET http://nmobi.kuwo.cn/mobi.s?f=web&type=convert_url_with_sign&br=<br>&rid=<rid>&source=<client>&user=0
```

- `br`：`2000kflac`（flac 档）/ `320kmp3` / `128kmp3`。
- `source` 按顺序试 4 个：
  1. `kwplayerhd_ar_4.3.0.8_tianbao_T1A_qirui.apk`
  2. `kwplayercar_ar_6.0.0.9_B_jiakong_vh.apk`
  3. `kwplayercar_ar_6.0.1.0_apk_keluze.apk`
  4. `kwplayer_ar_4.4.2.7_B_nuoweida_vh.apk`
  （前三条对 VIP 歌可能只回 6 秒试听，第 1 条能拿整首）
- 判据（缺一不可）：`code == 200`、`data.url` 是 http、`data.format` ∈ `{mp3,flac,m4a,ogg,wav,ape}`（**`mflac`/`mgg` 是加密容器，直接跳过**）、`data.bitrate > 1`（==1 是试听/提示音）、直链后缀认得、`Range 0-63` 实测总长 ≥ 128KB 且不等于 `252992` / `208879`（已知提示音大小）、音频头魔数匹配（`fLaC` / `ID3` / 帧同步 `FF Ex` / `OggS` / `RIFF` / `ftyp`）；要 flac 档时 `format` 和后缀都必须是 flac。

### ② 旧 DES 接口（兜底）

```
GET http://mobi.kuwo.cn/mobi.s?f=kuwo&q=<encryptquery(query)>
query = user=0&corp=kuwo&source=kwplayer_ar_5.1.0.0_B_jiakong_vh.apk&p2p=1&type=convert_url2&sig=0&format=<flac|mp3>&rid=<rid>
```

- **必须用 `User-Agent: okhttp/3.10.0`**（桌面 Chrome UA 会拿到 HTTP 200 + 空 body，服务端风控）。
- 响应纯文本，逐行找 `url=`，截到第一个 `$` 或空格为止。
- 同样要过后缀 + 实测内容校验。

### ③ 第三方聚合（最后）

`http://music.nxinxz.com/kw.php?id=<rid>&level=lossless&type=json` → `https://musicapi.haitangw.net/music/kw.php?id=<rid>&level=lossless&type=json`，取 `data.url`（同样过 `_link_ok`）。

> `best` 质量顺序：flac ①②③ → mp3 ①②③；`high` 质量 mp3 优先。

## 酷我 DES 小端位序变体（旧接口 q 参数）

```
encryptquery(query) = base64( crypt(utf8(query), SECRET_KEY_SONG="ylzsxkwm", mode=0) )
```

与标准 DES 的两点不同（最容易误判成 bug 的地方）：
1. 密钥按**小端**解释（`int.from_bytes(key, 'little')`），位序整体镜像；
2. `E` 与 `PC2` 表的 `-1` 位**恰好都在每个字节的高 2 位**（下标 6,7 / 14,15 / …）⇒ 中间值 R 每个字节 ≤ 0x3F，SBOX 可直接用字节值当下标（`SBOX[b][idx]`，行数只有 64 不越界）。

金标（`tests/selftest.py` 已锁）：
- `"A"` → 原始字节 `95107a178705ab6e` → base64 `lRB6F4cFq24=`
- `"ABCDEFGH"` → `a0f03aec7f26f6f46a63488853e41dd1` → `oPA67H8m9vRqY0iIU+Qd0Q==`

## 已验证命令

```bash
python3 scripts/musicdl.py download "晴天 周杰伦" -s kuwo --quality high -o /tmp/md-out   # 320k mp3
python3 scripts/musicdl.py url kuwo 228908                                               # best → flac
```
