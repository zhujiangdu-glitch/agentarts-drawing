"""Versioned AES-256-GCM envelope for model files (runtime decrypt)."""

from __future__ import annotations

import base64
import json
import struct
from dataclasses import dataclass

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"MDLENC01"
VERSION = 1
_PREFIX = struct.Struct(">8sBI")


class ModelEnvelopeError(ValueError):
    pass


@dataclass(frozen=True)
class EnvelopeHeader:
    model_id: str
    model_version: str
    key_id: str
    nonce: bytes
    plaintext_size: int


def parse_envelope(blob: bytes) -> tuple[EnvelopeHeader, bytes, bytes]:
    if len(blob) < _PREFIX.size + 16:
        raise ModelEnvelopeError("encrypted model is truncated")
    magic, version, header_len = _PREFIX.unpack_from(blob)
    if magic != MAGIC:
        raise ModelEnvelopeError("invalid encrypted-model magic")
    if version != VERSION:
        raise ModelEnvelopeError(f"unsupported encrypted-model version: {version}")
    start = _PREFIX.size
    end = start + header_len
    header_bytes = blob[start:end]
    raw = json.loads(header_bytes)
    nonce = base64.b64decode(raw["nonce"], validate=True)
    header = EnvelopeHeader(
        model_id=str(raw["model_id"]),
        model_version=str(raw["model_version"]),
        key_id=str(raw["key_id"]),
        nonce=nonce,
        plaintext_size=int(raw["plaintext_size"]),
    )
    return header, header_bytes, blob[end:]


def decrypt_bytes(blob: bytes, *, key: bytes) -> bytes:
    header, header_bytes, ciphertext = parse_envelope(blob)
    plain = AESGCM(key).decrypt(header.nonce, ciphertext, header_bytes)
    if len(plain) != header.plaintext_size:
        raise ModelEnvelopeError("decrypted model size does not match header")
    return plain
