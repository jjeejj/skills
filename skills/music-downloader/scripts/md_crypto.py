"""md_crypto.py — 各音乐平台签名/加密原语（纯 Python 标准库，零第三方依赖）

包含：
  1. AES-128-CBC + PKCS7（网易云 weapi 两轮 AES；QQ QIMEI 注册的 AES 段）
  2. 网易云 weapi：明文 JSON -> params / encSecKey / form 体
  3. QQ QIMEI36 注册报文签名：RSA PKCS#1 v1.5 + md5 签名（公钥来自官方客户端，公开值）
  4. 酷我 DES 小端位序变体：encryptquery(query) = base64(crypt(utf8(query)))
  5. 酷狗 CDN key：md5(hash + "kgcloudv2")

金标向量见 tests/selftest.py（离线回归金标，改算法后必须逐字节一致）。
"""

import base64
import hashlib
import json
import os
import random
import time

# ============================================================
# 1. AES-128（ECB 单块 + CBC + PKCS7）
# ============================================================


def _gmul(a, b):
    p = 0
    for _ in range(8):
        if b & 1:
            p ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1B
        b >>= 1
    return p


def _make_sbox():
    inv = [0] * 256
    for x in range(1, 256):
        for y in range(1, 256):
            if _gmul(x, y) == 1:
                inv[x] = y
                break
    sbox = [0] * 256
    for x in range(256):
        s = inv[x]
        r = s
        for shift in (1, 2, 3, 4):
            r ^= ((s << shift) | (s >> (8 - shift))) & 0xFF
        sbox[x] = r ^ 0x63
    return sbox


_AES_SBOX = _make_sbox()
assert _AES_SBOX[0x00] == 0x63 and _AES_SBOX[0x01] == 0x7C and _AES_SBOX[0x53] == 0xED


def _aes_expand_key(key: bytes):
    if len(key) != 16:
        raise ValueError("AES-128 需要 16 字节密钥")
    w = [list(key[i * 4:(i + 1) * 4]) for i in range(4)]
    rcon = 1
    for i in range(4, 44):
        t = list(w[i - 1])
        if i % 4 == 0:
            t = [_AES_SBOX[b] for b in (t[1], t[2], t[3], t[0])]
            t[0] ^= rcon
            rcon = _gmul(rcon, 2)
        w.append([w[i - 4][j] ^ t[j] for j in range(4)])
    return w


def _aes_encrypt_block(block: bytes, w) -> bytes:
    s = [[block[r + 4 * c] for c in range(4)] for r in range(4)]

    def add_key(rnd):
        for c in range(4):
            for r in range(4):
                s[r][c] ^= w[rnd * 4 + c][r]

    add_key(0)
    for rnd in range(1, 11):
        for r in range(4):
            for c in range(4):
                s[r][c] = _AES_SBOX[s[r][c]]
        for r in range(1, 4):
            s[r] = s[r][r:] + s[r][:r]
        if rnd != 10:
            for c in range(4):
                a = [s[r][c] for r in range(4)]
                s[0][c] = _gmul(a[0], 2) ^ _gmul(a[1], 3) ^ a[2] ^ a[3]
                s[1][c] = a[0] ^ _gmul(a[1], 2) ^ _gmul(a[2], 3) ^ a[3]
                s[2][c] = a[0] ^ a[1] ^ _gmul(a[2], 2) ^ _gmul(a[3], 3)
                s[3][c] = _gmul(a[0], 3) ^ a[1] ^ a[2] ^ _gmul(a[3], 2)
        add_key(rnd)
    return bytes(s[r][c] for c in range(4) for r in range(4))


def aes128_cbc_encrypt(key: bytes, iv: bytes, plaintext) -> bytes:
    """AES-128-CBC + PKCS7（PKCS7 填充由本函数完成，调用方别再自己填）。"""
    if isinstance(plaintext, str):
        plaintext = plaintext.encode("utf-8")
    pad = 16 - (len(plaintext) % 16)
    data = plaintext + bytes([pad]) * pad
    w = _aes_expand_key(key)
    out = bytearray()
    prev = iv
    for i in range(0, len(data), 16):
        blk = bytes(a ^ b for a, b in zip(data[i:i + 16], prev))
        ct = _aes_encrypt_block(blk, w)
        out += ct
        prev = ct
    return bytes(out)


# ============================================================
# 2. 网易云 weapi
# ============================================================

NETEASE_IV = "0102030405060708"
NETEASE_KEY_ONE = "0CoJUm6Qyw8W8jud"
NETEASE_KEY_TWO = "xYz9Kq2LmN8pR4sT"
NETEASE_PUB_EXP = 65537
NETEASE_MODULUS_HEX = (
    "e0b509f6259df8642dbc35662901477df22677ec152b5ff68ace615bb7b725152b3ab17a876aea8a5aa76d2e417629ec4ee341f56135fccf695280104e0312ecbda92557c93870114af6c9d05c4f7f0c3685b7a46bee255932575cce10b424d813cfe4875d3e82047b97ddef52741d546b8e289dc6935b3ece0462db0a22b8e7"
)


def netease_aes_once(text: str, key: str) -> str:
    """单轮 AES-128-CBC + base64。"""
    ct = aes128_cbc_encrypt(key.encode(), NETEASE_IV.encode(), text.encode("utf-8"))
    return base64.b64encode(ct).decode("ascii")


def netease_weapi_params(json_text: str) -> str:
    """明文 JSON -> params（两轮 AES：先 KEY_ONE 再 KEY_TWO）。"""
    return netease_aes_once(netease_aes_once(json_text, NETEASE_KEY_ONE), NETEASE_KEY_TWO)


def netease_rsa_encrypt(key: str) -> str:
    """密钥 -> encSecKey：字符串整体反转后当大整数做 RSA（e=65537, 1024 位模数），左补零到 256 hex。"""
    m = int.from_bytes(key[::-1].encode("utf-8"), "big")
    c = pow(m, NETEASE_PUB_EXP, int(NETEASE_MODULUS_HEX, 16))
    return format(c, "x").zfill(256)


def _form_escape_b64(s: str) -> str:
    """form 体里的 base64 必须转义：'+'->%2B, '/'->%2F, '='->%3D（漏了服务端把 '+' 当空格读）。"""
    return s.replace("+", "%2B").replace("/", "%2F").replace("=", "%3D")


def netease_weapi_body(json_text: str) -> str:
    """明文 JSON -> POST form 体（params=...&encSecKey=...）。"""
    return (
        "params=" + _form_escape_b64(netease_weapi_params(json_text))
        + "&encSecKey=" + netease_rsa_encrypt(NETEASE_KEY_TWO)
    )


# ============================================================
# 3. QQ QIMEI36 注册（设备指纹）—— 公开常量来自 musicdl/qqutils.py
# ============================================================

QQ_SECRET = "ZdJqM15EeO2zWc08"
QQ_APP_KEY = "0AND0HD6FE4HY80F"
QQ_PROXY = "https://api.tencentmusic.com/tme/trpc/proxy"
QQ_PROXY_APPID = "qimei_qq_android"
QQ_PROXY_SIGN_SALT = "qimei_qq_androidpzAuCmaFAaFaHrdakPjLIEqKrGnSOOvH"
QQ_APP_VERSION = "13.2.5.8"
QQ_RAND_CHARS = "adbcdef1234567890"
QQ_MODULUS_HEX = (
    "c4231830a2eb5fc2827170641e79d80fec51bda9a22e4b4ab37d1f205a4ae44d928cda25879f66a3429051663312a127faf8a246bdaaf63918417e90d7c95b5908aa6a2d0f852e4a6770294a548ac1c2fe8f1f252fb826f4ac86ab9a00e7ce47d002a56e7c4b51eb889acc60ca6adbc9f72e81f4d31b1dd7464805264530ab1d"
)
QQ_PUB_EXP = 65537
# 注册失败时的兜底值（平台公开值；多人共用会被短时限流）
QQ_FALLBACK_Q36 = "6c9d3cd110abca9b16311cee10001e717614"


def _qq_rsa_pkcs1(msg: str) -> str:
    """RSA PKCS#1 v1.5（EM = 00 || 02 || PS || 00 || M，128 字节块）。"""
    m = msg.encode("utf-8")
    pslen = 128 - 3 - len(m)
    if pslen < 8:
        return ""
    ps = bytes(random.randint(1, 255) for _ in range(pslen))
    em = b"\x00\x02" + ps + b"\x00" + m
    v = int.from_bytes(em, "big")
    c = pow(v, QQ_PUB_EXP, int(QQ_MODULUS_HEX, 16))
    return format(c, "x").zfill(256)


def _qq_random_imei() -> str:
    head = "".join(str(random.randint(0, 9)) for _ in range(14))
    total = 0
    for i, ch in enumerate(head):
        d = int(ch)
        if i % 2 == 0:
            t = d * 2
            total += t // 10 + t % 10
        else:
            total += d
    return head + str(total * 9 % 10)


def _qq_random_beacon() -> str:
    stamp = "2026-10-01"
    r1 = str(random.randint(100000, 999999))
    r2 = str(random.randint(100000000, 999999999))
    special = {1, 2, 13, 14, 17, 18, 21, 22, 25, 26, 29, 30, 33, 34, 37, 38}
    out = []
    for i in range(1, 41):
        if i in special:
            out.append("k%d:%s%s.%s" % (i, stamp, r1, r2))
        elif i == 3:
            out.append("k3:0000000000000000")
        elif i == 4:
            out.append("k4:" + "".join(random.choice("123456789abcdef") for _ in range(16)))
        else:
            out.append("k%d:%d" % (i, random.randint(0, 9999)))
    return ";".join(out) + ";"


def qq_payload_json() -> str:
    """设备指纹 JSON（字段名/取值按平台 randompayloadbydevice 接口）。"""
    android_id = os.urandom(8).hex()
    reserved = json.dumps({
        "harmony": "0", "oz": "UhYmelwouA+V2nPWbOvLTgN2/m8jwGB+yUB5v9tysQg=",
        "oo": "Xecjt+9S1+f8Pz2VLSxgpw==", "kelong": "0",
        "uptimes": "2026-10-08 12:00:00", "clone": "0", "containe": "",
        "multiUser": "0", "bod": "Xiaomi", "dv": "sagit", "firstLevel": "",
        "manufact": "Xiaomi", "name": "MI 6", "host": "se.infra",
        "kernel": "Linux 5.4.0-54-generic",
    })
    return json.dumps({
        "androidId": android_id, "platformId": 1, "appKey": QQ_APP_KEY,
        "appVersion": QQ_APP_VERSION, "beaconIdSrc": _qq_random_beacon(),
        "brand": "Xiaomi", "channelId": "10003505", "cid": "",
        "imei": _qq_random_imei(), "imsi": "", "mac": "", "model": "MI 6",
        "networkType": "unknown", "oaid": "", "osVersion": "Android 10,level 29",
        "qimei": "", "qimei36": "", "sdkVersion": "1.2.13.6",
        "targetSdkVersion": "33", "audit": "", "userId": "{}",
        "packageId": "com.tencent.qqmusic", "deviceType": "Phone", "sdkName": "",
        "reserved": reserved,
    }, separators=(",", ":"), ensure_ascii=False)


def qq_qimei_payload(ts: int = None):
    """构造 QIMEI 注册请求：返回 (headers, body)，签名全部现算。"""
    if ts is None:
        ts = int(time.time())
    crypt_key = "".join(random.choice(QQ_RAND_CHARS) for _ in range(16))
    nonce = "".join(random.choice(QQ_RAND_CHARS) for _ in range(16))
    rsa_hex = _qq_rsa_pkcs1(crypt_key)
    key_b64 = base64.b64encode(bytes.fromhex(rsa_hex)).decode("ascii")
    params = base64.b64encode(
        aes128_cbc_encrypt(crypt_key.encode(), crypt_key.encode(), qq_payload_json().encode("utf-8"))
    ).decode("ascii")
    extra = '{"appKey":"%s"}' % QQ_APP_KEY
    sign = hashlib.md5(
        (key_b64 + params + str(ts * 1000) + nonce + QQ_SECRET + extra).encode("utf-8")
    ).hexdigest()
    hsign = hashlib.md5(
        (QQ_PROXY_APPID + QQ_PROXY_SIGN_SALT + str(ts)).encode("utf-8")
    ).hexdigest()
    headers = {
        "Host": "api.tencentmusic.com",
        "method": "GetQimei",
        "service": "trpc.tme_datasvr.qimeiproxy.QimeiProxy",
        "appid": QQ_PROXY_APPID,
        "sign": hsign,
        "user-agent": "QQMusic",
        "timestamp": str(ts),
        "Content-Type": "application/json",
    }
    body = (
        '{"app":0,"os":1,"qimeiParams":{"key":"%s","params":"%s","time":"%s","nonce":"%s","sign":"%s","extra":%s}}'
        % (key_b64, params, ts, nonce, sign, json.dumps(extra))
    )
    return headers, body


def qq_qimei_from_response(resp_obj) -> str:
    """解析双重编码响应：外层 data 是字符串，再解析一次才有 q36。"""
    if not isinstance(resp_obj, dict):
        return ""
    inner = resp_obj.get("data")
    if isinstance(inner, str):
        try:
            mid = json.loads(inner)
        except Exception:
            return ""
    elif isinstance(inner, dict):
        mid = inner
    else:
        return ""
    d = mid.get("data") if isinstance(mid, dict) else None
    if isinstance(d, dict) and d.get("q36"):
        return str(d["q36"])
    if isinstance(mid, dict):
        return str(mid.get("q36", "") or "")
    return ""


# ============================================================
# 4. 酷我 DES 小端位序变体（encryptquery）
# ============================================================
# 与标准 DES 的两点差异（移植时最容易误判的地方）：
#   ① 密钥按小端解释（int.from_bytes(key, 'little')），位序整体镜像；
#   ② E 与 PC2 表的 -1 位都在每个字节的高 2 位 ⇒ 中间值每个字节 <= 0x3F，
#      SBOX 可以直接用字节值当下标（行数只有 64 却不会越界）。

KW_MASK32 = 0xFFFFFFFF
KW_MASK64 = 0xFFFFFFFFFFFFFFFF
KW_SECRET_KEY_SONG = "ylzsxkwm"

KW_ROTLS = [1, 1, 2, 2, 2, 2, 2, 2, 1, 2, 2, 2, 2, 2, 2, 1]
KW_ROTMASK = [0, 0x100001, 0x300003]

KW_E = [
    31, 0, 1, 2, 3, 4, -1, -1, 3, 4, 5, 6, 7, 8, -1, -1,
    7, 8, 9, 10, 11, 12, -1, -1, 11, 12, 13, 14, 15, 16, -1, -1,
    15, 16, 17, 18, 19, 20, -1, -1, 19, 20, 21, 22, 23, 24, -1, -1,
    23, 24, 25, 26, 27, 28, -1, -1, 27, 28, 29, 30, 31, 30, -1, -1,
]

KW_IP1 = [
    39, 7, 47, 15, 55, 23, 63, 31, 38, 6, 46, 14, 54, 22, 62, 30,
    37, 5, 45, 13, 53, 21, 61, 29, 36, 4, 44, 12, 52, 20, 60, 28,
    35, 3, 43, 11, 51, 19, 59, 27, 34, 2, 42, 10, 50, 18, 58, 26,
    33, 1, 41, 9, 49, 17, 57, 25, 32, 0, 40, 8, 48, 16, 56, 24,
]

KW_IP2 = [
    57, 49, 41, 33, 25, 17, 9, 1, 59, 51, 43, 35, 27, 19, 11, 3,
    61, 53, 45, 37, 29, 21, 13, 5, 63, 55, 47, 39, 31, 23, 15, 7,
    56, 48, 40, 32, 24, 16, 8, 0, 58, 50, 42, 34, 26, 18, 10, 2,
    60, 52, 44, 36, 28, 20, 12, 4, 62, 54, 46, 38, 30, 22, 14, 6,
]

KW_PBOX = [
    15, 6, 19, 20, 28, 11, 27, 16, 0, 14, 22, 25, 4, 17, 30, 9,
    1, 7, 23, 13, 31, 26, 2, 8, 18, 12, 29, 5, 21, 10, 3, 24,
]

KW_PC1 = [
    56, 48, 40, 32, 24, 16, 8, 0, 57, 49, 41, 33, 25, 17, 9, 1,
    58, 50, 42, 34, 26, 18, 10, 2, 59, 51, 43, 35, 62, 54, 46, 38,
    30, 22, 14, 6, 61, 53, 45, 37, 29, 21, 13, 5, 60, 52, 44, 36,
    28, 20, 12, 4, 27, 19, 11, 3,
]

KW_PC2 = [
    13, 16, 10, 23, 0, 4, -1, -1, 2, 27, 14, 5, 20, 9, -1, -1,
    22, 18, 11, 3, 25, 7, -1, -1, 15, 6, 26, 19, 12, 1, -1, -1,
    40, 51, 30, 36, 46, 54, -1, -1, 29, 39, 50, 44, 32, 47, -1, -1,
    43, 48, 38, 55, 33, 52, -1, -1, 45, 41, 49, 35, 28, 31, -1, -1,
]

KW_SBOX = [
    [14, 4, 3, 15, 2, 13, 5, 3, 13, 14, 6, 9, 11, 2, 0, 5, 4, 1, 10, 12, 15, 6, 9, 10, 1, 8, 12, 7, 8, 11, 7, 0, 0, 15, 10, 5, 14, 4, 9, 10, 7, 8, 12, 3, 13, 1, 3, 6, 15, 12, 6, 11, 2, 9, 5, 0, 4, 2, 11, 14, 1, 7, 8, 13],
    [15, 0, 9, 5, 6, 10, 12, 9, 8, 7, 2, 12, 3, 13, 5, 2, 1, 14, 7, 8, 11, 4, 0, 3, 14, 11, 13, 6, 4, 1, 10, 15, 3, 13, 12, 11, 15, 3, 6, 0, 4, 10, 1, 7, 8, 4, 11, 14, 13, 8, 0, 6, 2, 15, 9, 5, 7, 1, 10, 12, 14, 2, 5, 9],
    [10, 13, 1, 11, 6, 8, 11, 5, 9, 4, 12, 2, 15, 3, 2, 14, 0, 6, 13, 1, 3, 15, 4, 10, 14, 9, 7, 12, 5, 0, 8, 7, 13, 1, 2, 4, 3, 6, 12, 11, 0, 13, 5, 14, 6, 8, 15, 2, 7, 10, 8, 15, 4, 9, 11, 5, 9, 0, 14, 3, 10, 7, 1, 12],
    [7, 10, 1, 15, 0, 12, 11, 5, 14, 9, 8, 3, 9, 7, 4, 8, 13, 6, 2, 1, 6, 11, 12, 2, 3, 0, 5, 14, 10, 13, 15, 4, 13, 3, 4, 9, 6, 10, 1, 12, 11, 0, 2, 5, 0, 13, 14, 2, 8, 15, 7, 4, 15, 1, 10, 7, 5, 6, 12, 11, 3, 8, 9, 14],
    [2, 4, 8, 15, 7, 10, 13, 6, 4, 1, 3, 12, 11, 7, 14, 0, 12, 2, 5, 9, 10, 13, 0, 3, 1, 11, 15, 5, 6, 8, 9, 14, 14, 11, 5, 6, 4, 1, 3, 10, 2, 12, 15, 0, 13, 2, 8, 5, 11, 8, 0, 15, 7, 14, 9, 4, 12, 7, 10, 9, 1, 13, 6, 3],
    [12, 9, 0, 7, 9, 2, 14, 1, 10, 15, 3, 4, 6, 12, 5, 11, 1, 14, 13, 0, 2, 8, 7, 13, 15, 5, 4, 10, 8, 3, 11, 6, 10, 4, 6, 11, 7, 9, 0, 6, 4, 2, 13, 1, 9, 15, 3, 8, 15, 3, 1, 14, 12, 5, 11, 0, 2, 12, 14, 7, 5, 10, 8, 13],
    [4, 1, 3, 10, 15, 12, 5, 0, 2, 11, 9, 6, 8, 7, 6, 9, 11, 4, 12, 15, 0, 3, 10, 5, 14, 13, 7, 8, 13, 14, 1, 2, 13, 6, 14, 9, 4, 1, 2, 14, 11, 13, 5, 0, 1, 10, 8, 3, 0, 11, 3, 5, 9, 4, 15, 2, 7, 8, 12, 15, 10, 7, 6, 12],
    [13, 7, 10, 0, 6, 9, 5, 15, 8, 4, 3, 10, 11, 14, 12, 5, 2, 11, 9, 6, 15, 12, 0, 3, 4, 1, 14, 13, 1, 2, 7, 8, 1, 2, 12, 15, 10, 4, 0, 3, 13, 14, 6, 9, 7, 8, 9, 6, 15, 1, 5, 12, 3, 10, 14, 5, 8, 7, 11, 0, 4, 13, 2, 11],
]


def _kw_shuffle(table, bits: int, value: int) -> int:
    out = 0
    for p in range(bits):
        src = table[p]
        if src >= 0 and ((value >> src) & 1) != 0:
            out |= (1 << p)
    return out & KW_MASK64


def _kw_subkeys(key_int: int, mode: int):
    keys = []
    cv = _kw_shuffle(KW_PC1, 56, key_int)
    for i in range(16):
        amt = KW_ROTLS[i]
        mask = KW_ROTMASK[amt]
        cv = (((cv & mask) << (28 - amt)) | ((cv & (KW_MASK64 - mask)) >> amt)) & KW_MASK64
        keys.append(_kw_shuffle(KW_PC2, 64, cv))
    if mode == 1:
        keys.reverse()
    return keys


def _kw_des64(keys, block: int) -> int:
    permuted = _kw_shuffle(KW_IP2, 64, block)
    halves = [permuted & KW_MASK32, (permuted >> 32) & KW_MASK32]
    for i in range(16):
        mixed = _kw_shuffle(KW_E, 64, halves[1]) ^ keys[i]
        bits = 0
        for b in range(7, -1, -1):
            idx = (mixed >> (b * 8)) & 0xFF
            bits = (bits << 4) | (KW_SBOX[b][idx] & 15)
        halves = [halves[1], (halves[0] ^ _kw_shuffle(KW_PBOX, 32, bits)) & KW_MASK32]
    pre = ((halves[0] & KW_MASK32) << 32) | (halves[1] & KW_MASK32)
    return _kw_shuffle(KW_IP1, 64, pre) & KW_MASK64


def _kw_append_bytes(out, value):
    for k in range(8):
        out.append((value >> (k * 8)) & 0xFF)


def _kw_key_from_string(key: str) -> int:
    bs = key.encode("utf-8")
    value = 0
    for i in range(min(8, len(bs))):
        value |= (bs[i] & 0xFF) << (i * 8)
    return value & KW_MASK64


def kw_crypt_bytes(msg: bytes, mode: int = 0):
    keys = _kw_subkeys(_kw_key_from_string(KW_SECRET_KEY_SONG), mode)
    out = []
    total = len(msg)
    full = total // 8
    for m in range(full):
        block = 0
        for i in range(8):
            block |= (msg[m * 8 + i] & 0xFF) << (i * 8)
        _kw_append_bytes(out, _kw_des64(keys, block & KW_MASK64))
    if (total % 8) != 0 or mode == 0:
        tail = 0
        for i in range(total % 8):
            tail |= (msg[full * 8 + i] & 0xFF) << (i * 8)
        _kw_append_bytes(out, _kw_des64(keys, tail & KW_MASK64))
    return bytes(out)


def kuwo_encrypt_query(query: str) -> str:
    """酷我 mobi.s 的 q 参数：base64(crypt(utf8(query), SECRET_KEY_SONG, mode=0))。"""
    return base64.b64encode(kw_crypt_bytes(query.encode("utf-8"), 0)).decode("ascii")


# ============================================================
# 5. 酷狗 CDN key
# ============================================================


def kugou_cdn_key(audio_hash: str) -> str:
    """key = md5(hash + 'kgcloudv2')（hash 原样，大小写敏感）。"""
    return hashlib.md5((audio_hash + "kgcloudv2").encode("utf-8")).hexdigest()


def md5_hex(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()
