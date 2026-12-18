"""用主密钥（MK）加密/解密 DEK，供 License Server 落盘保护。"""

from __future__ import annotations

import base64
import os
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_AAD = b"dek-wrap-v1"


def parse_master_key(value: str) -> bytes:
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("master_key 不能为空")
    if len(raw) == 64 and all(c in "0123456789abcdefABCDEF" for c in raw):
        key = bytes.fromhex(raw)
    else:
        key = raw.encode("utf-8")
    if len(key) != 32:
        raise ValueError("master_key 必须是 32 字节（64 位 hex 或 32 字符 ASCII）")
    return key


def wrap_dek(dek: bytes, master_key: bytes) -> dict[str, str]:
    if len(dek) != 32:
        raise ValueError("DEK 必须是 32 字节")
    nonce = os.urandom(12)
    ciphertext = AESGCM(master_key).encrypt(nonce, dek, _AAD)
    return {
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
    }


def unwrap_dek(wrapped: dict[str, Any], master_key: bytes) -> bytes:
    nonce = base64.b64decode(str(wrapped["nonce"]), validate=True)
    ciphertext = base64.b64decode(str(wrapped["ciphertext"]), validate=True)
    dek = AESGCM(master_key).decrypt(nonce, ciphertext, _AAD)
    if len(dek) != 32:
        raise ValueError("解包后的 DEK 长度无效")
    return dek
