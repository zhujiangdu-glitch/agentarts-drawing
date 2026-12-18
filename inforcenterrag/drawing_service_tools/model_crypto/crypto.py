"""Versioned AES-256-GCM envelope for Ultralytics .pt files."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import struct
from dataclasses import dataclass
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"MDLENC01"
VERSION = 1
_PREFIX = struct.Struct(">8sBI")


class ModelEnvelopeError(ValueError):
    """The encrypted model envelope is malformed or cannot be authenticated."""


@dataclass(frozen=True)
class EnvelopeHeader:
    model_id: str
    model_version: str
    key_id: str
    nonce: bytes
    plaintext_size: int

    def to_dict(self) -> dict:
        return {
            "algorithm": "AES-256-GCM",
            "key_id": self.key_id,
            "model_id": self.model_id,
            "model_version": self.model_version,
            "nonce": base64.b64encode(self.nonce).decode("ascii"),
            "plaintext_size": self.plaintext_size,
        }


def _canonical_json(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def generate_dek() -> bytes:
    return AESGCM.generate_key(bit_length=256)


def encrypt_bytes(plain: bytes, *, key: bytes, model_id: str, model_version: str, key_id: str) -> bytes:
    if len(key) != 32:
        raise ValueError("AES-256-GCM requires a 32-byte key")
    nonce = os.urandom(12)
    header = EnvelopeHeader(model_id, model_version, key_id, nonce, len(plain))
    header_bytes = _canonical_json(header.to_dict())
    ciphertext = AESGCM(key).encrypt(nonce, plain, header_bytes)
    return _PREFIX.pack(MAGIC, VERSION, len(header_bytes)) + header_bytes + ciphertext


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
    if header_len <= 0 or end + 16 > len(blob):
        raise ModelEnvelopeError("invalid encrypted-model header length")
    header_bytes = blob[start:end]
    try:
        raw = json.loads(header_bytes)
        if raw["algorithm"] != "AES-256-GCM":
            raise ModelEnvelopeError("unsupported encryption algorithm")
        nonce = base64.b64decode(raw["nonce"], validate=True)
        if len(nonce) != 12:
            raise ModelEnvelopeError("invalid GCM nonce")
        header = EnvelopeHeader(
            model_id=str(raw["model_id"]),
            model_version=str(raw["model_version"]),
            key_id=str(raw["key_id"]),
            nonce=nonce,
            plaintext_size=int(raw["plaintext_size"]),
        )
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ModelEnvelopeError("invalid encrypted-model header") from exc
    return header, header_bytes, blob[end:]


def decrypt_bytes(blob: bytes, *, key: bytes) -> bytes:
    header, header_bytes, ciphertext = parse_envelope(blob)
    try:
        plain = AESGCM(key).decrypt(header.nonce, ciphertext, header_bytes)
    except Exception as exc:
        raise ModelEnvelopeError("model authentication/decryption failed") from exc
    if len(plain) != header.plaintext_size:
        raise ModelEnvelopeError("decrypted model size does not match header")
    return plain


def encrypt_file(source: Path, destination: Path, **metadata: str) -> tuple[bytes, str]:
    plain = source.read_bytes()
    key = generate_dek()
    blob = encrypt_bytes(plain, key=key, **metadata)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(blob)
    restored = decrypt_bytes(destination.read_bytes(), key=key)
    if hashlib.sha256(restored).digest() != hashlib.sha256(plain).digest():
        destination.unlink(missing_ok=True)
        raise ModelEnvelopeError("post-encryption verification failed")
    return key, hashlib.sha256(plain).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()
