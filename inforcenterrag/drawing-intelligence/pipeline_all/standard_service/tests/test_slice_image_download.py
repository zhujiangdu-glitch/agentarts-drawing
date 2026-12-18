"""切片主图下载：manager 定位 + API 404/200。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from drawing_review_service.config.loader import load_config
from standard_service.api import app as api_mod
from standard_service.standards.manager import SliceImageError, StandardManager
from standard_service.standards.models import StandardJob, StandardJobStatus


def _seed_standard(tmp_path: Path, *, with_image: bool = True, content_empty: bool = False) -> str:
    sid = "std_img_dl"
    work = tmp_path / "standards" / sid
    slice_out = work / "slice_output"
    slices_dir = slice_out / "slices"
    slices_dir.mkdir(parents=True)
    img_rel = "slices/s_t_p001_01.jpg"
    img_path = slice_out / img_rel
    if with_image:
        img_path.write_bytes(b"\xff\xd8\xff\xd9")  # 最小 jpeg 头尾占位
    manifest = {
        "document": "demo",
        "slices": [
            {
                "slice_id": "s_t_p001_01",
                "image": img_rel if with_image else None,
                "content_empty": content_empty,
            }
        ],
    }
    (slice_out / "slices_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )
    job = StandardJob(
        standard_id=sid,
        name="demo",
        source_filename="demo.pdf",
        source_pdf_path=str(work / "demo.pdf"),
        status=StandardJobStatus.READY,
        work_dir=str(work),
        slice_output_dir=str(slice_out),
        slices_manifest_path=str(slice_out / "slices_manifest.json"),
    )
    (work / "standard.json").write_text(json.dumps(job.to_dict(), ensure_ascii=False), encoding="utf-8")
    return sid


def test_get_slice_image_path_ok(tmp_path, monkeypatch):
    cfg = load_config()
    monkeypatch.setattr(cfg, "standards_dir", tmp_path / "standards")
    sid = _seed_standard(tmp_path, with_image=True)
    mgr = StandardManager(cfg)
    path = mgr.get_slice_image_path(sid, "s_t_p001_01")
    assert path.is_file()
    assert path.name == "s_t_p001_01.jpg"


@pytest.mark.parametrize(
    "kwargs,code",
    [
        ({"with_image": False}, "SLICE_NO_IMAGE"),
        ({"with_image": True, "content_empty": True}, "SLICE_NO_IMAGE"),
    ],
)
def test_get_slice_image_path_no_image(tmp_path, monkeypatch, kwargs, code):
    cfg = load_config()
    monkeypatch.setattr(cfg, "standards_dir", tmp_path / "standards")
    sid = _seed_standard(tmp_path, **kwargs)
    mgr = StandardManager(cfg)
    with pytest.raises(SliceImageError) as ei:
        mgr.get_slice_image_path(sid, "s_t_p001_01")
    assert ei.value.code == code


def test_get_slice_image_path_not_found(tmp_path, monkeypatch):
    cfg = load_config()
    monkeypatch.setattr(cfg, "standards_dir", tmp_path / "standards")
    sid = _seed_standard(tmp_path)
    mgr = StandardManager(cfg)
    with pytest.raises(SliceImageError) as ei:
        mgr.get_slice_image_path(sid, "s_missing")
    assert ei.value.code == "SLICE_NOT_FOUND"
    with pytest.raises(SliceImageError) as ei2:
        mgr.get_slice_image_path("no_such", "s_t_p001_01")
    assert ei2.value.code == "STANDARD_NOT_FOUND"


def test_api_slice_image_download(tmp_path, monkeypatch):
    cfg = load_config()
    monkeypatch.setattr(cfg, "standards_dir", tmp_path / "standards")
    sid = _seed_standard(tmp_path, with_image=True)
    mgr = StandardManager(cfg)
    monkeypatch.setattr(api_mod, "_manager", mgr)
    client = TestClient(api_mod.app)

    ok = client.get(f"/v1/standards/{sid}/slices/s_t_p001_01/image")
    assert ok.status_code == 200
    assert ok.headers.get("content-type", "").startswith("image/")
    assert ok.content[:2] == b"\xff\xd8"

    missing = client.get(f"/v1/standards/{sid}/slices/s_nope/image")
    assert missing.status_code == 404
    body = missing.json()
    detail = body.get("detail") or {}
    if isinstance(detail, dict):
        assert detail.get("code") == "SLICE_NOT_FOUND"
    else:
        assert "切片" in str(detail)
