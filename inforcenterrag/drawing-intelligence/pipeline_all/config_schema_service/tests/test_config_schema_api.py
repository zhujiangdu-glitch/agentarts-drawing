"""config-schema-service API 冒烟测试。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from config_schema_service.api.app import app


def test_health() -> None:
    client = TestClient(app)
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["service"] == "config-schema-service"
