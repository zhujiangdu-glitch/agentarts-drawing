"""薄 batch 状态聚合与序列化。"""

from __future__ import annotations

from drawing_review_service.recognition.schemas import (
    RecognitionBatch,
    RecognitionBatchStatus,
    aggregate_batch_status,
)


def test_aggregate_batch_status():
    assert aggregate_batch_status([]) == RecognitionBatchStatus.FAILED
    assert aggregate_batch_status(["pending", "pending"]) == RecognitionBatchStatus.PENDING
    assert aggregate_batch_status(["running", "pending"]) == RecognitionBatchStatus.RUNNING
    assert aggregate_batch_status(["completed", "running"]) == RecognitionBatchStatus.RUNNING
    assert aggregate_batch_status(["completed", "completed"]) == RecognitionBatchStatus.COMPLETED
    assert aggregate_batch_status(["failed", "create_failed"]) == RecognitionBatchStatus.FAILED
    assert aggregate_batch_status(["completed", "failed"]) == RecognitionBatchStatus.PARTIAL


def test_batch_roundtrip():
    b = RecognitionBatch(
        batch_id="abc",
        status=RecognitionBatchStatus.RUNNING,
        recognition_ids=["r1", "r2"],
        items=[
            {"recognition_id": "r1", "status": "completed"},
            {"recognition_id": "r2", "status": "running"},
        ],
        requested_tracks=["text"],
        batch_upload_id="bu1",
        created_at="t0",
    )
    data = b.to_dict()
    assert data["job_count"] == 2
    restored = RecognitionBatch.from_dict(data)
    assert restored.batch_id == "abc"
    assert restored.recognition_ids == ["r1", "r2"]
    assert restored.status == RecognitionBatchStatus.RUNNING
