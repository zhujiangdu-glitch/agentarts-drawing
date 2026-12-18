"""配置管理上传：file_crypto.enabled 时先判密再解密。"""

from __future__ import annotations

from pathlib import Path

from drawing_review_service.config.loader import load_config
from drawing_review_service.template_config.manager import TemplateConfigManager


def _mgr(tmp_path: Path, monkeypatch, *, enabled: bool) -> TemplateConfigManager:
    cfg = load_config()
    monkeypatch.setattr(cfg, "template_config_dir", tmp_path / "template_config")
    monkeypatch.setattr(cfg, "file_crypto_enabled", enabled)
    monkeypatch.setattr(cfg, "file_crypto_base_url", "http://example.invalid:18074")
    monkeypatch.setattr(cfg, "file_crypto_timeout_sec", 30)
    monkeypatch.setattr(cfg, "file_crypto_keep_ciphertext", True)
    monkeypatch.setattr(cfg, "file_crypto_plaintext_subdir", "plain")
    monkeypatch.setattr(cfg, "file_crypto_extensions", None)
    mgr = TemplateConfigManager(cfg)
    # 不真正跑抽取线程
    monkeypatch.setattr(
        mgr,
        "_run_extract_job",
        lambda *a, **k: None,
    )
    return mgr


def test_template_upload_plain_when_disabled(tmp_path, monkeypatch) -> None:
    mgr = _mgr(tmp_path, monkeypatch, enabled=False)
    payload = mgr.upload_templates([("tpl.pdf", b"%PDF-1.4 fake")])
    assert payload["templates"]
    rec = payload["templates"][-1]
    assert Path(rec["pdf_path"]).name == "tpl.pdf"
    assert Path(rec["pdf_path"]).read_bytes() == b"%PDF-1.4 fake"


def test_template_upload_uses_plain_when_encrypted(tmp_path, monkeypatch) -> None:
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
    payload = mgr.upload_templates([("tpl.pdf", b"cipher")])
    rec = payload["templates"][-1]
    assert Path(rec["pdf_path"]).parent.name == "plain"
    assert Path(rec["pdf_path"]).read_bytes() == b"%PDF-1.4 plain"


def test_template_upload_decrypt_failure_blocked(tmp_path, monkeypatch) -> None:
    mgr = _mgr(tmp_path, monkeypatch, enabled=True)

    def _fail(*_a, **_k):
        raise RuntimeError("decrypt down")

    monkeypatch.setattr(
        "drawing_review_service.parse.file_crypto_client.maybe_decrypt_staged_file",
        _fail,
    )
    try:
        mgr.upload_templates([("bad.pdf", b"cipher")])
        raise AssertionError("应抛出解密失败")
    except ValueError as e:
        assert "解密失败" in str(e)
