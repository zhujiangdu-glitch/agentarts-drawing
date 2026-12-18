import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from drawing_review_service.api.app import app


@pytest.fixture
def client():
    return TestClient(app)


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_meta(client):
    r = client.get("/api/meta")
    assert r.status_code == 200
    data = r.json()
    assert "text_areas" in data
    assert "annotation_classes" in data
    assert "annotation_attributes" in data
    assert "annotation_targets" in data
    assert len(data["annotation_attributes"]) >= 1
    assert all(a["group"] == "attribute" for a in data["annotation_attributes"])
    assert "ui" in data
    assert "report_rerun_enabled" in data["ui"]
    assert "nl_rule_preflight_to_structured_enabled" in data["ui"]
    assert isinstance(data["ui"]["nl_rule_preflight_to_structured_enabled"], bool)
    assert "nl_rule_smart_validate_enabled" in data["ui"]
    assert isinstance(data["ui"]["nl_rule_smart_validate_enabled"], bool)
    assert "nl_overlap_semantic_enabled" in data["ui"]
    assert isinstance(data["ui"]["nl_overlap_semantic_enabled"], bool)


def test_rule_package_rename_and_delete(client):
    created = client.post("/api/rule-packages", json={"name": "API测试包"}).json()
    pid = created["package_id"]
    renamed = client.put(f"/api/rule-packages/{pid}", json={"name": "API测试包重命名"})
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "API测试包重命名"
    deleted = client.delete(f"/api/rule-packages/{pid}")
    assert deleted.status_code == 200
    assert deleted.json()["ok"] is True


def test_rule_editor_schema(client):
    r = client.get("/api/rule-editor/schema")
    assert r.status_code == 200
    data = r.json()
    assert "dimensionTypes" in data
    assert "ruleEditor" in data
    assert isinstance(data["dimensionTypes"], list)


def test_create_rule(client):
    r = client.post(
        "/api/rules",
        json={
            "name": "测试规则",
            "rule_type": "TEXT_AREA",
            "target_area_or_class": "title_block",
            "audit_prompt": "检查图号",
        },
    )
    assert r.status_code == 200
    assert r.json()["rule_id"]


def test_delete_job_not_found(client):
    r = client.delete("/api/jobs/nonexistent_job_id")
    assert r.status_code == 404


def test_batch_delete_jobs(client):
    r = client.post("/api/jobs/batch-delete", json={"job_ids": []})
    assert r.status_code == 400
    r2 = client.post("/api/jobs/batch-delete", json={"job_ids": ["missing_a", "missing_b"]})
    assert r2.status_code == 200
    assert r2.json()["count"] == 0
    assert r2.json()["missing"] == ["missing_a", "missing_b"]


def test_inspect_batch_upload(client, tmp_path):
    from drawing_review_service.jobs.manager import JobManager
    from drawing_review_service.config import load_config

    cfg = load_config()
    mgr = JobManager(cfg)
    png1 = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    meta = mgr.stage_upload_batch([(png1, "a.png"), (png1, "b.png")])
    assert meta["file_count"] == 2
    assert len(meta["files"]) == 2
    assert meta["batch_upload_id"]


def test_update_rule(client):
    created = client.post(
        "/api/rules",
        json={
            "name": "可编辑规则",
            "rule_type": "TEXT_AREA",
            "target_area_or_class": "title_block",
            "audit_prompt": "原始提示",
        },
    ).json()
    rid = created["rule_id"]
    updated = client.put(
        f"/api/rules/{rid}",
        json={
            "name": "已更新规则",
            "target_area_or_class": "bom",
            "audit_prompt": "新提示",
        },
    )
    assert updated.status_code == 200
    body = updated.json()
    assert body["name"] == "已更新规则"
    assert body["target_area_or_class"] == "bom"
    assert body["audit_prompt"] == "新提示"


def test_rerun_job_not_found(client):
    r = client.post("/api/jobs/nonexistent/rerun", json={})
    assert r.status_code == 404


def test_rerun_job_no_cache(client):
    r = client.post("/api/jobs/fake_job_id/rerun", json={"rule_ids": ["x"]})
    assert r.status_code == 404


def test_batch_delete_rules(client):
    ids = []
    for i in range(2):
        r = client.post(
            "/api/rules",
            json={
                "name": f"待删规则{i}",
                "rule_type": "TEXT_AREA",
                "target_area_or_class": "title_block",
                "audit_prompt": "x",
            },
        ).json()
        ids.append(r["rule_id"])
    resp = client.post("/api/rules/batch-delete", json={"rule_ids": ids})
    assert resp.status_code == 200
    assert resp.json()["deleted"] == 2


def test_copy_rules_to_package(client):
    pkg_a = client.post("/api/rule-packages", json={"name": "复制源包"}).json()
    pkg_b = client.post("/api/rule-packages", json={"name": "复制目标包"}).json()
    created = client.post(
        "/api/rules",
        json={
            "name": "待复制规则",
            "rule_type": "TEXT_AREA",
            "target_area_or_class": "title_block",
            "audit_prompt": "图号不能为空",
            "package_id": pkg_a["package_id"],
        },
    ).json()
    src_id = created["rule_id"]
    resp = client.post(
        "/api/rules/copy-to-package",
        json={"rule_ids": [src_id], "package_id": pkg_b["package_id"]},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["copied"] == 1
    assert body["package_id"] == pkg_b["package_id"]
    new_id = body["rules"][0]["rule_id"]
    assert new_id != src_id

    rules = client.get("/api/rules").json()
    by_id = {r["rule_id"]: r for r in rules}
    assert src_id in by_id
    assert new_id in by_id
    assert by_id[src_id]["package_id"] == pkg_a["package_id"]
    assert by_id[new_id]["package_id"] == pkg_b["package_id"]
    assert by_id[new_id]["name"].endswith("（副本）")
    assert by_id[new_id]["audit_prompt"] == "图号不能为空"


def test_parse_batch_file_invalid_index(client):
    from drawing_review_service.jobs.manager import JobManager
    from drawing_review_service.config import load_config

    mgr = JobManager(load_config())
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    meta = mgr.stage_upload_batch([(png, "a.png")])
    bid = meta["batch_upload_id"]

    rule = client.post(
        "/api/rules",
        json={
            "name": "解析单文件规则",
            "rule_type": "TEXT_AREA",
            "target_area_or_class": "title_block",
            "audit_prompt": "测试",
        },
    ).json()

    r = client.post(
        "/api/jobs/parse-batch-file",
        data={
            "batch_upload_id": bid,
            "file_index": 5,
            "rule_ids": json.dumps([rule["rule_id"]]),
        },
    )
    assert r.status_code == 400


def test_run_batch_file_invalid_index(client):
    from drawing_review_service.jobs.manager import JobManager
    from drawing_review_service.config import load_config

    mgr = JobManager(load_config())
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    meta = mgr.stage_upload_batch([(png, "a.png")])
    bid = meta["batch_upload_id"]

    rule = client.post(
        "/api/rules",
        json={
            "name": "批量单文件规则",
            "rule_type": "TEXT_AREA",
            "target_area_or_class": "title_block",
            "audit_prompt": "测试",
        },
    ).json()

    r = client.post(
        "/api/jobs/run-batch-file",
        data={
            "batch_upload_id": bid,
            "file_index": 9,
            "rule_ids": json.dumps([rule["rule_id"]]),
        },
    )
    assert r.status_code == 400
