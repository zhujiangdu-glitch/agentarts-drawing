"""InforCenter 前端传输加密 JSDes / EncryptDecrypt 的 Python 实现。

对应：
- 1_Server/Base/Js/JSDes.js  EncryptDecrypt
- 4_InforcenterClient/.../JSDes.cs

算法为 XXTEA：先把明文做 UTF-8 Base64，再按 32 位块加密，最后再 Base64。
登录页提交密码时：EncryptDecrypt.Encrypt(明文密码, UserID)。
独立校验场景一般直接用明文 + PassWordUtil，本模块仅在需要兼容前端密文时使用。
"""

from __future__ import annotations

import base64
from typing import List

_DELTA = 0x9E3779B9
_MASK = 0xFFFFFFFF


def _to_uint32(value: int) -> int:
    return value & _MASK


def _mx(z: int, y: int, summary: int, key_val: int) -> int:
    left = _to_uint32(
        _to_uint32((z >> 5) ^ _to_uint32(y << 2))
        + _to_uint32((y >> 3) ^ _to_uint32(z << 4))
    )
    right = _to_uint32(_to_uint32(summary ^ y) + _to_uint32(key_val ^ z))
    return _to_uint32(left ^ right)


def _str_to_longs(data: bytes, include_length: bool) -> List[int]:
    n = (len(data) + 3) // 4
    if include_length:
        result = [0] * (n + 1)
        result[n] = len(data)
    else:
        result = [0] * max(n, 1)
    for i, byte in enumerate(data):
        result[i >> 2] |= byte << ((i & 3) << 3)
    return [_to_uint32(x) for x in result]


def _longs_to_bytes(data: List[int], include_length: bool) -> bytes:
    if include_length:
        n = data[-1]
        if n < 0 or n > (len(data) - 1) * 4:
            raise ValueError("PassWord Decrypt Failed!")
    else:
        n = len(data) << 2
    out = bytearray(n)
    for i in range(n):
        out[i] = (data[i >> 2] >> ((i & 3) << 3)) & 0xFF
    return bytes(out)


def _xxtea_encrypt(v: List[int], k: List[int]) -> List[int]:
    n = len(v) - 1
    if n < 1:
        return v
    key = list(k)
    while len(key) < 4:
        key.append(0)
    z = v[n]
    q = 6 + 52 // (n + 1)
    summary = 0
    while q > 0:
        q -= 1
        summary = _to_uint32(summary + _DELTA)
        e = (summary >> 2) & 3
        for p in range(n):
            y = v[p + 1]
            v[p] = _to_uint32(v[p] + _mx(z, y, summary, key[(p & 3) ^ e]))
            z = v[p]
        y = v[0]
        v[n] = _to_uint32(v[n] + _mx(z, y, summary, key[(n & 3) ^ e]))
        z = v[n]
    return v


def _xxtea_decrypt(v: List[int], k: List[int]) -> List[int]:
    n = len(v) - 1
    if n < 1:
        return v
    key = list(k)
    while len(key) < 4:
        key.append(0)
    y = v[0]
    q = 6 + 52 // (n + 1)
    summary = _to_uint32(q * _DELTA)
    while summary != 0:
        e = (summary >> 2) & 3
        for p in range(n, 0, -1):
            z = v[p - 1]
            v[p] = _to_uint32(v[p] - _mx(z, y, summary, key[(p & 3) ^ e]))
            y = v[p]
        z = v[n]
        v[0] = _to_uint32(v[0] - _mx(z, y, summary, key[e]))
        y = v[0]
        summary = _to_uint32(summary - _DELTA)
    return v


def encrypt(source: str, key: str) -> str:
    """对应 JSDes.Encrypt / EncryptDecrypt.Encrypt。key 一般为用户 EID。"""
    if source == "":
        return ""
    inner = base64.b64encode(source.encode("utf-8"))
    v = _str_to_longs(inner, include_length=True)
    k = _str_to_longs(key.encode("utf-8"), include_length=False)
    encrypted = _longs_to_bytes(_xxtea_encrypt(v, k), include_length=False)
    return base64.b64encode(encrypted).decode("ascii")


def decrypt(source: str, key: str) -> str:
    """对应 JSDes.Decrypt / EncryptDecrypt.Decrypt。"""
    if source == "":
        return ""
    data = base64.b64decode(source)
    v = _str_to_longs(data, include_length=False)
    k = _str_to_longs(key.encode("utf-8"), include_length=False)
    plain_b64 = _longs_to_bytes(_xxtea_decrypt(v, k), include_length=True)
    try:
        return base64.b64decode(plain_b64).decode("utf-8")
    except Exception as ex:
        raise ValueError("PassWord Decrypt Failed!") from ex
