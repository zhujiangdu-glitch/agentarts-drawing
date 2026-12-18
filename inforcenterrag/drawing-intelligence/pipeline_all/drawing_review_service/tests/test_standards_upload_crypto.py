"""标准上传：file_crypto.enabled 时先判密再解密。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from drawing_review_service.config.loader import load_config
from drawing_review_service.standards.manager import StandardManager


def _mgr(tmp_path: Path, monkeypatch, *, enabled: bool) -> StandardManager:
    cfg = load_config()
    monkeypatch.setattr(cfg, "standards_dir", tmp_path / "standards")
    monkeypatch.setattr(cfg, "file_crypto_enabled", enabled)
    monkeypatch.setattr(cfg, "file_crypto_base_url", "http://example.invalid:18074")
    monkeypatch.setattr(cfg, "file_crypto_timeout_sec", 30)
    monkeypatch.setattr(cfg, "file_crypto_keep_ciphertext", True)
    monkeypatch.setattr(cfg, "file_crypto_plaintext_subdir", "plain")
    monkeypatch.setattr(cfg, "file_crypto_extensions", None)
    mgr = StandardManager(cfg)
    monkeypatch.setattr(mgr, "_start_pipeline", lambda *a, **k: None)
    return mgr


def test_upload_skips_crypto_when_disabled(tmp_path, monkeypatch) -> None:
    mgr = _mgr(tmp_path, monkeypatch, enabled=False)
    job = mgr.create_from_upload("gb.pdf", b"%PDF-1.4 fake", display_name="国标")
    assert job.source_filename == "gb.pdf"
    assert Path(job.source_pdf_path).name == "gb.pdf"
    assert Path(job.source_pdf_path).is_file()
    assert Path(job.source_pdf_path).read_bytes() == b"%PDF-1.4 fake"


def test_upload_uses_plain_path_when_encrypted(tmp_path, monkeypatch) -> None:
    mgr = _mgr(tmp_path, monkeypatch, enabled=True)

    def _decrypt(cfg, dest_path: Path):
        plain = dest_path.parent / "plain" / dest_path.name
        plain.parent.mkdir(parents=True, exist_ok=True)
        plain.write_bytes(b"%PDF-1.4 plain")
        return {
            "file_crypto": True,
            "encrypted": True,
            "staged_path": str(plain),
            "ciphertext_path": str(dest_path),
        }

    monkeypatch.setattr(
        "drawing_review_service.parse.file_crypto_client.maybe_decrypt_staged_file",
        _decrypt,
    )
    job = mgr.create_from_upload("ent.pdf", b"cipher", display_name="企标")
    assert Path(job.source_pdf_path).name == "ent.pdf"
    assert Path(job.source_pdf_path).parent.name == "plain"
    assert Path(job.source_pdf_path).read_bytes() == b"%PDF-1.4 plain"


def test_upload_decrypt_failure_blocked_when_enabled(tmp_path, monkeypatch) -> None:
    mgr = _mgr(tmp_path, monkeypatch, enabled=True)

    def _fail(*_a, **_k):
        raise RuntimeError("decrypt down")

    monkeypatch.setattr(
        "drawing_review_service.parse.file_crypto_client.maybe_decrypt_staged_file",
        _fail,
    )
    try:
        mgr.create_from_upload("bad.pdf", b"cipher")
        raise AssertionError("应抛出解密失败")
    except ValueError as e:
        assert "解密失败" in str(e)
    assert not list((tmp_path / "standards").glob("*"))
