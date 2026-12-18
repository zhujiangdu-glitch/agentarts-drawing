"""上传工具与 /v1/extract/upload 冒烟。"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from text_extract_service.api import app as app_mod
from text_extract_service.api.upload_utils import (
    guess_upload_suffix,
    parse_pages_form,
    resolve_upload_image,
)


def test_guess_upload_suffix_pdf_magic() -> None:
    assert guess_upload_suffix("x.bin", b"%PDF-1.4....") == ".pdf"
    assert guess_upload_suffix("a.PNG", b"\x89PNG") == ".png"


def test_parse_pages_form() -> None:
    assert parse_pages_form(None) is None
    assert parse_pages_form("1,2，3") == [1, 2, 3]


def test_resolve_upload_image_png(tmp_path: Path) -> None:
    content = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
    path, warnings = resolve_upload_image(
        tmp_path, filename="page.png", content=content, dpi=150
    )
    assert path.name == "input.png"
    assert path.is_file()
    assert warnings == []


def test_resolve_upload_image_rejects_unknown(tmp_path: Path) -> None:
    try:
        resolve_upload_image(tmp_path, filename="a.exe", content=b"MZ....", dpi=150)
        assert False, "expected ValueError"
    except ValueError as e:
        assert "不支持" in str(e)


def test_upload_empty_file() -> None:
    client = TestClient(app_mod.app)
    r = client.post(
        "/v1/extract/upload",
        files={"file": ("empty.png", b"", "image/png")},
    )
    assert r.status_code == 400


def test_upload_unsupported_type() -> None:
    client = TestClient(app_mod.app)
    r = client.post(
        "/v1/extract/upload",
        files={"file": ("x.exe", b"MZ....", "application/octet-stream")},
    )
    assert r.status_code == 400


def test_upload_image_mocked_pipeline() -> None:
    """不跑真实 Layout/OCR/VLM，只验证落盘 + 响应契约。"""
    fake = app_mod.ExtractResponse(
        task_id="will-be-overwritten",
        status="done",
        text_areas={"title_block": [{"label": "图号", "value": "A1"}], "bom": [], "revisions": []},
        artifacts={"text_merged_json": "/tmp/merged.json"},
    )

    def _fake_inline(body: app_mod.ExtractRequest, task_id: str) -> app_mod.ExtractResponse:
        assert Path(body.image_path).is_file()
        assert Path(body.output_dir).is_dir()
        return app_mod.ExtractResponse(
            task_id=task_id,
            status=fake.status,
            text_areas=fake.text_areas,
            artifacts=dict(fake.artifacts),
            parse_warnings=[],
        )

    client = TestClient(app_mod.app)
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    with patch.object(app_mod, "_run_inline", side_effect=_fake_inline):
        r = client.post(
            "/v1/extract/upload",
            files={"file": ("demo.png", png, "image/png")},
            data={"dpi": "150", "job_label": "demo"},
        )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["status"] == "done"
    assert data["text_areas"]["title_block"][0]["label"] == "图号"
    assert data["artifacts"].get("upload_work_root")
    assert data["artifacts"].get("upload_image_path")
    assert Path(data["artifacts"]["upload_image_path"]).is_file()
