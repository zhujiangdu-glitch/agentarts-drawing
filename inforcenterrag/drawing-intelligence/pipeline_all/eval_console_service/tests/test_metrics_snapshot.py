"""metrics_snapshot 单元测试。"""

from __future__ import annotations

from pathlib import Path

from eval_console_service.metrics_snapshot import (
    MetricsSnapshotStore,
    diff_summaries,
    extract_metric_rows,
)


def _mini_summary(**overrides):
    base = {
        "run_id": "r1",
        "dataset_id": "ds1",
        "audit_source": "pred",
        "timing": {"run_total_sec": 100},
        "gt_a": {"micro": {"recall": 0.9, "precision": 0.8}, "table": {"miss_rate": 0.1}},
        "gt_t": {
            "micro": {
                "exact_rate": 0.7,
                "none_correct_rate": 0.1,
                "partial_rate": 0.2,
            }
        },
        "gt_e": {"micro": {"f1": 0.75, "precision": 0.7, "recall": 0.8}, "macro": {"f1": 0.74}},
        "audit_slots": {
            "slots_n": 1000,
            "audited_n": 100,
            "skip_n": 900,
            "audited_rate": 0.1,
        },
        "gt_c": {"text": {"rate": 1.0}, "annotation": {"rate": 0.0}},
        "gt_c_oracle": {
            "missing_n": 0,
            "extra_n": 0,
            "skip_ok_n": 5,
            "content_wrong_n": 1,
            "content_ok_n": 10,
        },
    }
    base.update(overrides)
    return base


def test_extract_and_diff_improved(tmp_path: Path):
    b = _mini_summary()
    c = _mini_summary()
    c["gt_t"]["micro"]["exact_rate"] = 0.8
    c["gt_c_oracle"]["content_wrong_n"] = 0
    diff = diff_summaries(
        b,
        c,
        baseline_meta={
            "kind": "snap",
            "id": "s1",
            "label": "v1",
            "dataset_id": "ds1",
            "audit_source": "pred",
        },
        candidate_meta={
            "kind": "run",
            "id": "r2",
            "label": "r2",
            "dataset_id": "ds1",
            "audit_source": "pred",
        },
    )
    by_key = {r["key"]: r for r in diff["rows"]}
    assert by_key["gt_t.exact"]["trend"] == "improved"
    assert by_key["oracle.wrong"]["trend"] == "improved"
    assert diff["summary"]["improved"] >= 2
    assert not diff["warnings"]


def test_snapshot_store_roundtrip(tmp_path: Path):
    store = MetricsSnapshotStore(tmp_path / "snaps")
    meta = store.create(
        summary=_mini_summary(),
        label="v1-改前",
        note="baseline",
        run_id="r1",
        dataset_id="ds1",
        audit_source="pred",
    )
    assert meta["snap_id"].startswith("ms_")
    items = store.list_snapshots()
    assert len(items) == 1
    doc = store.get(meta["snap_id"], with_summary=True)
    assert doc["summary"]["audit_slots"]["slots_n"] == 1000
    store.update_meta(meta["snap_id"], label="v1-改前-renamed")
    assert store.get(meta["snap_id"])["label"] == "v1-改前-renamed"
    store.delete(meta["snap_id"])
    assert store.list_snapshots() == []


def test_extract_skips_missing_blocks():
    rows = extract_metric_rows(
        {"audit_source": "gt_ann", "gt_c_oracle": {"missing_n": 1, "extra_n": 0}}
    )
    keys = {r["key"] for r in rows}
    assert "oracle.missing" in keys
    assert "gt_a.recall" not in keys
