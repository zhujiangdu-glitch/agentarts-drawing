"""file_crypto：解密后 staged_path 必须用容器可见路径。"""

from __future__ import annotations

from types import SimpleNamespace
from pathlib import Path

from drawing_review_service.parse.file_crypto_client import maybe_decrypt_staged_file


def test_maybe_decrypt_prefers_local_plain_over_resolved_host_path(tmp_path: Path, monkeypatch) -> None:
    cipher = tmp_path / "a.prt"
    cipher.write_bytes(b"cipher")
    plain = tmp_path / "plain" / "a.prt"
    plain.parent.mkdir()
    plain.write_bytes(b"plain")

    cfg = SimpleNamespace(
        file_crypto_enabled=True,
        file_crypto_base_url="http://example.invalid:18074",
        file_crypto_timeout_sec=30,
        file_crypto_keep_ciphertext=True,
        file_crypto_plaintext_subdir="plain",
        file_crypto_extensions=None,
    )

    class _FakeClient:
        cfg = SimpleNamespace(extensions=None, plaintext_subdir="plain")

        def inspect_path(self, _p):
            return {"encrypted": True, "kind": "encrypted", "elapsed_ms": 1}

        def decrypt_path(self, _src, _out):
            return {
                "decrypted": True,
                "kind": "encrypted",
                "output_path": "/data/host-only/plain/a.prt",
                "elapsed_ms": 2,
            }

    monkeypatch.setattr(
        "drawing_review_service.parse.file_crypto_client.client_from_review_config",
        lambda _c: _FakeClient(),
    )
    meta = maybe_decrypt_staged_file(cfg, cipher)
    assert meta["encrypted"] is True
    assert meta["staged_path"] == str(plain)
    assert "/data/host-only/" not in meta["staged_path"]
