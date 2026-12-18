"""orientation API 单测（upload / artifacts）。"""

from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from orientation_service.config.loader import OrientationServiceConfig
from orientation_service.api import app as app_module


@pytest.fixture
def client_cfg(tmp_path, monkeypatch):
    cfg = OrientationServiceConfig(
        config_path=tmp_path / "cfg.yaml",
        host="127.0.0.1",
        port=8069,
        public_base_url="http://test:8069",
        base_dir=tmp_path,
        layout_base_url="http://127.0.0.1:8068",
        layout_mode="path",
        layout_conf=0.5,
        layout_timeout_sec=60,
        vote_top_k=5,
        vote_classes=("table", "note"),
        layout_box_pad=8,
        paddle_device=None,
        paddle_model_name="PP-LCNet_x1_0_doc_ori",
        paddle_inference="http",
        upright_filename="page_upright.png",
        raw={},
    )
    monkeypatch.setattr(app_module, "_cfg", cfg)
    return cfg


def test_upload_returns_work_id_and_urls(client_cfg):

    fake_result = {
        "source_image_path": "/tmp/input.png",
        "upright_image_path": "",
        "detected_rotation_deg": 90,
        "correction_rotation_deg": 90,
        "correction_applied": True,
        "detected_dir": "右",
        "fallback": None,
        "n_table_note": 3,
        "n_used": 3,
        "vote_counts": {"90": 3},
        "tie_break": False,
        "slices": [],
        "elapsed_sec": 1.0,
    }

    def _fake_correct(image_path, output_dir, **kwargs):
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        dest = out / "page_upright.png"
        dest.write_bytes(b"upright")
        fake_result["upright_image_path"] = str(dest)
        fake_result["source_image_path"] = str(image_path)
        return fake_result

    client = TestClient(app_module.app)
    with patch.object(app_module, "correct_orientation", side_effect=_fake_correct):
        resp = client.post(
            "/v1/orientation/correct/upload",
            files={"file": ("drawing.png", b"fake-png", "image/png")},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["input_mode"] == "upload"
    assert body["work_id"]
    assert body["artifact_urls"]["upright"].endswith("/upright")
    assert body["detected_rotation_deg"] == 90
    assert "upright_image_path" not in body
    assert "parse_image_path" not in body
    assert "source_image_path" not in body
    assert "orientation_json" not in body


def test_path_response_includes_local_paths(client_cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(app_module, "_cfg", client_cfg)
    fake_result = {
        "source_image_path": "/tmp/in.png",
        "upright_image_path": "/tmp/out/page_upright.png",
        "detected_rotation_deg": 0,
        "correction_rotation_deg": 0,
        "correction_applied": False,
        "detected_dir": "上",
        "fallback": "no_note_or_table",
        "n_table_note": 0,
        "n_used": 0,
        "vote_counts": {"0": 0, "90": 0, "180": 0, "270": 0},
        "tie_break": False,
        "slices": [],
        "elapsed_sec": 0.5,
    }

    def _fake_correct(image_path, output_dir, **kwargs):
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        dest = out / "page_upright.png"
        dest.write_bytes(b"upright")
        fake_result["upright_image_path"] = str(dest)
        fake_result["source_image_path"] = str(image_path)
        return fake_result

    img = tmp_path / "page.png"
    img.write_bytes(b"png")
    client = TestClient(app_module.app)
    with patch.object(app_module, "correct_orientation", side_effect=_fake_correct):
        resp = client.post(
            "/v1/orientation/correct",
            json={"image_path": str(img), "output_dir": str(tmp_path / "out")},
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["input_mode"] == "path"
    assert body["upright_image_path"]
    assert "artifact_urls" not in body or body.get("artifact_urls") in ({}, None)


def test_download_upright_after_upload(client_cfg):
    tmp_path = client_cfg.base_dir

    work_id = "abc123"
    root = tmp_path / "jobs" / work_id
    root.mkdir(parents=True)
    (root / "page_upright.png").write_bytes(b"png-content")

    client = TestClient(app_module.app)
    resp = client.get(f"/v1/orientation/artifacts/{work_id}/upright")
    assert resp.status_code == 200
    assert resp.content == b"png-content"
