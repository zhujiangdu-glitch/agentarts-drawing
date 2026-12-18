#!/usr/bin/env python3
"""生成 License Server 使用的 Ed25519 签名密钥对。"""

from __future__ import annotations

import argparse
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 Ed25519 签名密钥对")
    parser.add_argument(
        "--output-dir",
        default=str(Path(__file__).resolve().parents[1] / "license_server" / "keys"),
    )
    args = parser.parse_args()
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    private = out / "signing_private.pem"
    public = out / "signing_public.pem"
    if private.exists() or public.exists():
        print(f"[SKIP] 密钥已存在: {out}")
        return 0
    key = ed25519.Ed25519PrivateKey.generate()
    private.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    public.write_bytes(
        key.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    )
    print(f"[OK] private -> {private}")
    print(f"[OK] public  -> {public}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
