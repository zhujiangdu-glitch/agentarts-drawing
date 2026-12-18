"""CAD 解析产物幂等缓存单测。"""

from __future__ import annotations

import json
from pathlib import Path

from drawing_review_service.parse.cad_artifacts import ensure_cad_artifacts, _load_ready
from drawing_review_service.parse.cad_source_client import CadParseArtifacts


def test_load_ready_missing(tmp_path: Path) -> None:
    assert _load_ready(tmp_path / "cad_source") is None


def test_ensure_cad_artifacts_cached(tmp_path: Path, monkeypatch) -> None:
    src = (tmp_path / "x.dwg").resolve()
    cad_dir = tmp_path / "cad_source"
    cad_dir.mkdir(parents=True)
    (cad_dir / "drawing.pdf").write_bytes(b"%PDF-1.4")
    (cad_dir / "dimensions.json").write_text("{}", encoding="utf-8")
    (cad_dir / "text.json").write_text('{"pages":[]}', encoding="utf-8")
    (cad_dir / ".ready.json").write_text(
        json.dumps(
            {
                "parse_job_id": "j1",
                "page_count": 1,
                "source_format": "DWG",
                "status": "succeeded",
                "source_path": str(src),
                "model_paths": [],
            }
        ),
        encoding="utf-8",
    )

    called = {"n": 0}

    class _FakeClient:
        def parse_and_download(self, *a, **k):
            called["n"] += 1
            raise AssertionError("should not call")

    class _Cfg:
        pass

    art = ensure_cad_artifacts(
        cad_dir,
        src,
        _Cfg(),
        cad_client=_FakeClient(),  # type: ignore[arg-type]
    )
    assert called["n"] == 0
    assert art.parse_job_id == "j1"


def test_ensure_cad_artifacts_without_client_uses_cad_factory(tmp_path: Path, monkeypatch) -> None:
    """未传入 cad_client 时必须调用 CAD 工厂，不能被解密模块的同名导入盖掉。"""
    src = tmp_path / "a.dwg"
    src.write_bytes(b"dwg")
    cad_dir = tmp_path / "cad_source"
    called = {"n": 0, "fmt": ""}

    class _FakeClient:
        def parse_and_download(self, source, work_dir, **kwargs):
            called["n"] += 1
            work_dir = Path(work_dir)
            return CadParseArtifacts(
                parse_job_id="j2",
                work_dir=work_dir,
                pdf_path=work_dir / "drawing.pdf",
                dimensions_json_path=work_dir / "dimensions.json",
                text_json_path=work_dir / "text.json",
                page_count=1,
                source_format="DWG",
                status="succeeded",
            )

    def _factory(cfg, *, source_format=""):
        called["fmt"] = source_format
        return _FakeClient()

    monkeypatch.setattr(
        "drawing_review_service.parse.cad_artifacts.client_from_review_config",
        _factory,
    )

    class _Cfg:
        file_crypto_enabled = False

    art = ensure_cad_artifacts(cad_dir, src, _Cfg())
    assert called["n"] == 1
    assert called["fmt"] == "DWG"
    assert art.parse_job_id == "j2"
