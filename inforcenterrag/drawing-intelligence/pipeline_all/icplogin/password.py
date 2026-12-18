"""InforCenter PassWordUtil 的 Python 实现。

对应 C#：Hoteam.InforCenter.Service.Interface.PassWord.PassWordUtil
算法：Rijndael（AES-256-CBC）+ PasswordDeriveBytes（SHA1，100 次）
明文编码：Encoding.Unicode（UTF-16LE），与 MSDN/Obviex 示例及平台 DLL 一致
盐值：{ 0x49, 0x76, 0x61, 0x6e, 0x20, 0x4d, 0x65, 0x64, 0x76, 0x65, 0x64, 0x65, 0x76 }

存储规则（与 ApiBaseUtility.ApiLoginCheck 一致）：
    raw = user.EID + 明文密码
    USERPWD = "##ENC##" + Encrypt(raw, raw)
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from typing import Optional

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad

ENC_PWD_PRE = "##ENC##"
INIT_PWD = "##XYZ##"
DISPLAY_PWD = "##ABCD1234efgh##"

# "Ivan Medvedev"
_SALT = bytes(
    [0x49, 0x76, 0x61, 0x6E, 0x20, 0x4D, 0x65, 0x64, 0x76, 0x65, 0x64, 0x65, 0x76]
)
_ITERATIONS = 100


class PasswordDeriveBytes:
    """对齐 .NET System.Security.Cryptography.PasswordDeriveBytes.GetBytes。

    与 PBKDF1 的差异（必须逐字节复现，否则 Key/IV 对不上平台 DLL）：
    1. 先算 baseValue = SHA1^{iterations-1}(password || salt)
    2. 后续块是 SHA1(ASCII计数器 || baseValue) 只哈希一次，不再迭代 100 次
    3. 同一实例必须先 GetBytes(32) 再 GetBytes(16)
    4. 复现 .NET 源码里 leftover 拷贝的 off-by 缺陷（BlockCopy 用 ib 当偏移）
    """

    def __init__(
        self,
        password: str,
        salt: bytes,
        iterations: int = _ITERATIONS,
        hash_name: str = "sha1",
    ) -> None:
        self._password = password.encode("utf-8")
        self._salt = salt or b""
        self._iterations = iterations
        self._hash_name = hash_name
        self._prefix = 0
        self._base: Optional[bytes] = None
        self._extra: Optional[bytes] = None
        self._extra_count = 0

    def get_bytes(self, count: int) -> bytes:
        ib = 0
        out = bytearray(count)
        if self._base is None:
            self._compute_base_value()
        elif self._extra is not None:
            ib = len(self._extra) - self._extra_count
            if ib >= count:
                out[0:count] = self._extra[
                    self._extra_count : self._extra_count + count
                ]
                if ib > count:
                    self._extra_count += count
                else:
                    self._extra = None
                return bytes(out)
            # .NET 已知缺陷：偏移写成了 ib，不是 _extraCount
            out[0:ib] = self._extra[ib : ib + ib]
            self._extra = None

        rgb = self._compute_bytes(count - ib)
        out[ib:count] = rgb[0 : count - ib]
        if len(rgb) + ib > count:
            self._extra = rgb
            self._extra_count = count - ib
        return bytes(out)

    def _compute_base_value(self) -> None:
        hasher = hashlib.new(self._hash_name)
        hasher.update(self._password)
        hasher.update(self._salt)
        base = hasher.digest()
        for _ in range(1, self._iterations - 1):
            base = hashlib.new(self._hash_name, base).digest()
        self._base = base

    def _hash_prefix(self) -> bytes:
        if self._prefix > 999:
            raise ValueError("PasswordDeriveBytes 派生字节过多")
        rgb = bytearray(b"000")
        cb = 0
        if self._prefix >= 100:
            rgb[0] = ord("0") + self._prefix // 100
            cb += 1
        if self._prefix >= 10:
            rgb[cb] = ord("0") + (self._prefix % 100) // 10
            cb += 1
        prefix = b""
        if self._prefix > 0:
            rgb[cb] = ord("0") + (self._prefix % 10)
            cb += 1
            prefix = bytes(rgb[:cb])
        self._prefix += 1
        return prefix

    def _compute_bytes(self, count: int) -> bytes:
        assert self._base is not None
        hash_len = hashlib.new(self._hash_name).digest_size
        out = bytearray(((count + hash_len - 1) // hash_len) * hash_len)
        written = 0
        while written < count:
            hasher = hashlib.new(self._hash_name)
            hasher.update(self._hash_prefix())
            hasher.update(self._base)
            digest = hasher.digest()
            out[written : written + hash_len] = digest
            written += hash_len
        return bytes(out)


def _codec(encoding: str) -> str:
    if encoding.lower() in ("unicode", "utf-16", "utf-16-le"):
        return "utf-16-le"
    return "utf-8"


def encrypt(original: str, key: str, encoding: str = "unicode") -> str:
    """对应 PassWordUtil.Encrypt。明文按 Encoding.Unicode（UTF-16LE）编码，与 MSDN/Obviex 示例一致。"""
    if original is None:
        return ""
    clear = original.encode(_codec(encoding))
    pdb = PasswordDeriveBytes(key, _SALT)
    aes_key = pdb.get_bytes(32)
    iv = pdb.get_bytes(16)
    cipher = AES.new(aes_key, AES.MODE_CBC, iv)
    encrypted = cipher.encrypt(pad(clear, AES.block_size))
    return base64.b64encode(encrypted).decode("ascii")


def decrypt(encrypted: str, key: str, encoding: str = "unicode") -> str:
    """对应 PassWordUtil.Decrypt。"""
    if not encrypted:
        return ""
    data = base64.b64decode(encrypted)
    pdb = PasswordDeriveBytes(key, _SALT)
    aes_key = pdb.get_bytes(32)
    iv = pdb.get_bytes(16)
    cipher = AES.new(aes_key, AES.MODE_CBC, iv)
    clear = unpad(cipher.decrypt(data), AES.block_size)
    return clear.decode(_codec(encoding))


def get_db_pwd(original: str) -> str:
    """对应 PassWordUtil.GetDBPWD：加上 ##ENC## 前缀。"""
    if original is None:
        return ENC_PWD_PRE
    if original.startswith(ENC_PWD_PRE):
        return original
    return ENC_PWD_PRE + original


def hash_for_store(user_id: str, plain_password: str, encoding: str = "unicode") -> str:
    """计算写入 USERINFO.USERPWD 的值（与平台保存密码一致）。"""
    raw = f"{user_id}{plain_password}"
    return get_db_pwd(encrypt(raw, raw, encoding=encoding))


def verify_stored_password(
    user_id: str,
    plain_password: str,
    stored: str,
    encoding: str = "unicode",
) -> bool:
    """校验明文密码是否与库中 USERPWD 一致。"""
    if stored is None:
        return False
    stored = str(stored).strip()
    if stored == INIT_PWD:
        return False
    expected = hash_for_store(user_id, plain_password, encoding=encoding)
    if hmac.compare_digest(expected, stored):
        return True
    other = "utf-8" if encoding.lower() in ("unicode", "utf-16", "utf-16-le") else "unicode"
    return hmac.compare_digest(
        hash_for_store(user_id, plain_password, encoding=other), stored
    )
