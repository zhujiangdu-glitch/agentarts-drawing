"""node_check_snapshot 单元测试。"""

from __future__ import annotations

from pathlib import Path

from eval_console_service.node_check_snapshot import (
    NodeCheckSnapshotStore,
    diff_node_check_summaries,
)


def _summary(*, exact_n=14, miss_n=2, wrong_n=3, scored_n=17, drawings=None):
    return {
        "kind": "table_tags",
        "micro": {
            "exact_n": exact_n,
            "miss_n": miss_n,
            "wrong_n": wrong_n,
            "scored_n": scored_n,
            "exact_rate": (exact_n / scored_n) if scored_n else None,
        },
        "drawings": drawings
        or [
            {
                "drawing_id": "d1",
                "status": "DONE",
                "exact_n": 2,
                "miss_n": 1,
                "wrong_n": 0,
                "scored_n": 3,
                "exact_rate": 2 / 3,
            },
            {
                "drawing_id": "d2",
                "status": "DONE",
                "exact_n": 1,
                "miss_n": 0,
                "wrong_n": 1,
                "scored_n": 2,
                "exact_rate": 0.5,
            },
        ],
    }


def test_diff_overall_and_drawings():
    b = _summary()
    c = _summary(exact_n=15, miss_n=1, wrong_n=3, scored_n=17)
    c["drawings"] = [
        {
            "drawing_id": "d1",
            "status": "DONE",
            "exact_n": 3,
            "miss_n": 0,
            "wrong_n": 0,
            "scored_n": 3,
            "exact_rate": 1.0,
        },
        {
            "drawing_id": "d2",
            "status": "DONE",
            "exact_n": 0,
            "miss_n": 1,
            "wrong_n": 1,
            "scored_n": 2,
            "exact_rate": 0.0,
        },
    ]
    diff = diff_node_check_summaries(
        b,
        c,
        baseline_meta={"kind": "snap", "id": "s1", "label": "v1", "dataset_id": "ds"},
        candidate_meta={"kind": "check", "id": "nc1", "label": "v2", "dataset_id": "ds"},
    )
    by_key = {r["key"]: r for r in diff["overall_rows"]}
    assert by_key["micro.exact_rate"]["trend"] == "improved"
    assert by_key["micro.miss_n"]["trend"] == "improved"
    assert diff["summary"]["drawings_n"] == 2
    by_d = {r["drawing_id"]: r for r in diff["drawing_rows"]}
    assert by_d["d1"]["trend"] == "improved"
    assert by_d["d2"]["trend"] == "regressed"
    assert not diff["warnings"]


def test_snapshot_store_roundtrip(tmp_path: Path):
    store = NodeCheckSnapshotStore(tmp_path / "ncs")
    meta = store.create(
        summary=_summary(),
        label="改前",
        note="baseline",
        source_check_id="nc_1",
        source_run_id="run_1",
        source_run_name="demo",
        dataset_id="ds1",
        duration_sec=12.5,
    )
    assert meta["snap_id"].startswith("ncs_")
    assert meta["exact_n"] == 14
    items = store.list_snapshots()
    assert len(items) == 1
    doc = store.get(meta["snap_id"], with_summary=True)
    assert len(doc["summary"]["drawings"]) == 2
    store.update_meta(meta["snap_id"], label="改前-renamed")
    assert store.get(meta["snap_id"])["label"] == "改前-renamed"
    store.delete(meta["snap_id"])
    assert store.list_snapshots() == []


def test_diff_dataset_warning():
    diff = diff_node_check_summaries(
        _summary(),
        _summary(),
        baseline_meta={"dataset_id": "a", "source_run_id": "r1"},
        candidate_meta={"dataset_id": "b", "source_run_id": "r2"},
    )
    assert any("数据集" in w for w in diff["warnings"])
    assert any("源 Run" in w for w in diff["warnings"])
