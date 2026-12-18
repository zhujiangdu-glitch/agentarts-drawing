"""轨标记 done 前须已落盘 result.json。"""

from __future__ import annotations

import json
from pathlib import Path

from drawing_review_service.recognition.persist import (
    job_dir,
    load_job,
    save_job,
    track_result_path,
    track_result_ready,
    write_track_result,
)
from drawing_review_service.recognition.schemas import RecognitionJob, RecognitionStatus, TrackStatus


def test_write_track_result_updates_meta_after_file(tmp_path: Path) -> None:
    root = tmp_path / "recognize_jobs"
    rid = "a" * 32
    job = RecognitionJob(
        recognition_id=rid,
        status=RecognitionStatus.RUNNING,
        source_filename="x.pdf",
        media_type="pdf",
        source_path="/tmp/x.pdf",
        image_path="/tmp/x.pdf",
        requested_tracks=["text"],
        tracks={"text": TrackStatus.RUNNING.value},
    )
    save_job(root, job)
    payload = {"text_areas": {}, "image_path": "/tmp/page.png"}
    write_track_result(root, rid, "text", status=TrackStatus.DONE, payload=payload)

    assert track_result_ready(root, rid, "text")
    on_disk = json.loads(track_result_path(root, rid, "text").read_text(encoding="utf-8"))
    assert on_disk["status"] == TrackStatus.DONE.value
    assert on_disk["payload"] == payload

    reloaded = load_job(root, rid)
    assert reloaded is not None
    assert reloaded.tracks["text"] == TrackStatus.DONE.value
    assert job_dir(root, rid).is_dir()
