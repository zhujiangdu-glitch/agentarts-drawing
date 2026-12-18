"""text-extract-service API 冒烟测试。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from text_extract_service.api.app import app


def test_health() -> None:
    client = TestClient(app)
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert "queue" in body


def test_get_job_not_found() -> None:
    client = TestClient(app)
    r = client.get("/v1/jobs/nonexistent")
    assert r.status_code == 404


def test_extract_sync_missing_file() -> None:
    client = TestClient(app)
    r = client.post(
        "/v1/extract/sync",
        json={
            "image_path": "/__text_extract_test__/no_such_file.png",
            "output_dir": "/__text_extract_test__/out",
        },
    )
    assert r.status_code == 400
