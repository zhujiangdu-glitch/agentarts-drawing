"""任务 store 单元测试。"""

from __future__ import annotations

from pathlib import Path

from text_extract_service.jobs.store import ExtractTask, TaskStore


def test_task_store_roundtrip(tmp_path: Path) -> None:
    store = TaskStore(tmp_path)
    task = ExtractTask(
        task_id="abc123",
        status="pending",
        image_path="/tmp/a.png",
        output_dir="/tmp/out",
        job_label="test.pdf",
    )
    store.create(task)
    loaded = store.get("abc123")
    assert loaded is not None
    assert loaded.status == "pending"
    assert loaded.job_label == "test.pdf"
    assert loaded.job_kind == "full"

    loaded.status = "done"
    store.save(loaded)
    again = store.get("abc123")
    assert again is not None
    assert again.status == "done"


def test_task_store_table_extract_fields(tmp_path: Path) -> None:
    store = TaskStore(tmp_path)
    task = ExtractTask(
        task_id="te_1",
        status="pending",
        job_kind="table_extract",
        text_coord_dir="/tmp/page_001",
        tags_by_crop={"table_00": ["title_block"]},
    )
    store.create(task)
    loaded = store.get("te_1")
    assert loaded is not None
    assert loaded.job_kind == "table_extract"
    assert loaded.text_coord_dir.endswith("page_001")
    assert loaded.tags_by_crop["table_00"] == ["title_block"]
