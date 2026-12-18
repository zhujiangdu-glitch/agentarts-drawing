"""config-schema-service 样式库 API 测试。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from config_schema_service.api import app as api_module
from config_schema_service.api.app import app
from drawing_review_service.config.loader import load_config
from config_schema_service.style_config.manager import StyleConfigManager


def test_style_config_api_crud(tmp_path: Path, monkeypatch) -> None:
    cfg = replace(
        load_config(),
        data_dir=tmp_path,
        rules_dir=tmp_path / "rules",
        jobs_dir=tmp_path / "jobs",
        uploads_dir=tmp_path / "uploads",
        standards_dir=tmp_path / "standards",
        template_config_dir=tmp_path / "template_config",
        style_config_dir=tmp_path / "style_config",
    )
    monkeypatch.setattr(api_module, "_cfg", cfg)
    monkeypatch.setattr(api_module, "_style_manager", StyleConfigManager(cfg))

    client = TestClient(app)

    r = client.get("/v1/style-config")
    assert r.status_code == 200
    assert r.json()["fonts"]

    r = client.post("/v1/style-config/fonts", json={"name": "测试字体"})
    assert r.status_code == 200
    font = next(item for item in r.json()["fonts"] if item["name"] == "测试字体")

    r = client.patch(
        f"/v1/style-config/fonts/{font['id']}",
        json={"name": "测试字体改"},
    )
    assert r.status_code == 200

    r = client.post("/v1/style-config/colors", json={"color": "#ff0000"})
    assert r.status_code == 200
    color = next(item for item in r.json()["colors"] if item["hex"] == "#ff0000")

    r = client.delete(f"/v1/style-config/fonts/{font['id']}")
    assert r.status_code == 200
    assert all(item["id"] != font["id"] for item in r.json()["fonts"])

    r = client.delete(f"/v1/style-config/colors/{color['id']}")
    assert r.status_code == 200
