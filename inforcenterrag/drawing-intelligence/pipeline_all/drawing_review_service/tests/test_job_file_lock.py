"""job.json 跨进程文件锁与并发写入。"""

from __future__ import annotations

import json
import multiprocessing as mp
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

from drawing_review_service.config import load_config
from drawing_review_service.jobs.job_file_lock import atomic_write_text, job_json_lock
from drawing_review_service.jobs.manager import JobManager
from drawing_review_service.models.schemas import JobStatus, ReviewJob


def _mark_track(jobs_dir: str, job_id: str, track: str) -> None:
    cfg = replace(load_config(), jobs_dir=Path(jobs_dir))
    mgr = JobManager(cfg)
    mgr._set_audit_track_status(job_id, track, "done")


def _write_job_json(jobs_dir: str, job_id: str, suffix: str) -> None:
    job_dir = Path(jobs_dir) / job_id
    payload = json.dumps({"marker": suffix}, ensure_ascii=False)
    with job_json_lock(job_dir):
        atomic_write_text(job_dir / "job.json", payload)


def test_atomic_write_uses_unique_tmp_names(tmp_path):
    target = tmp_path / "job.json"
    atomic_write_text(target, '{"a": 1}')
    atomic_write_text(target, '{"a": 2}')
    assert json.loads(target.read_text(encoding="utf-8"))["a"] == 2
    leftovers = list(tmp_path.glob("job.json.*.tmp"))
    assert leftovers == []


def test_job_json_lock_serializes_concurrent_atomic_writes(tmp_path):
    job_id = "lock-test"
    job_dir = tmp_path / job_id
    job_dir.mkdir()
    atomic_write_text(job_dir / "job.json", '{"marker": "init"}')

    ctx = mp.get_context("spawn")
    procs = [
        ctx.Process(target=_write_job_json, args=(str(tmp_path), job_id, "text")),
        ctx.Process(target=_write_job_json, args=(str(tmp_path), job_id, "annotation")),
    ]
    for p in procs:
        p.start()
    for p in procs:
        p.join(timeout=30)
        assert p.exitcode == 0

    data = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
    assert data["marker"] in ("text", "annotation")


def test_set_audit_track_status_parallel_on_disk(tmp_path):
    jobs_dir = tmp_path / "jobs"
    jobs_dir.mkdir()
    cfg = replace(load_config(), jobs_dir=jobs_dir)
    mgr = JobManager(cfg)
    job = ReviewJob(
        job_id="j-disk",
        image_path="/tmp/x.png",
        rule_ids=["a"],
        status=JobStatus.AUDITING,
    )
    job.audit_status.text = "pending"
    job.audit_status.annotations = "pending"
    mgr._save_job(job)

    ctx = mp.get_context("spawn")
    procs = [
        ctx.Process(target=_mark_track, args=(str(jobs_dir), job.job_id, "text")),
        ctx.Process(target=_mark_track, args=(str(jobs_dir), job.job_id, "annotation")),
    ]
    for p in procs:
        p.start()
    for p in procs:
        p.join(timeout=30)
        assert p.exitcode == 0

    out = mgr.get_job(job.job_id)
    assert out is not None
    assert out.audit_status.text == "done"
    assert out.audit_status.annotations == "done"


def test_set_audit_track_status_parallel_threads_on_disk(tmp_path):
    jobs_dir = tmp_path / "jobs"
    jobs_dir.mkdir()
    cfg = replace(load_config(), jobs_dir=jobs_dir)
    mgr = JobManager(cfg)
    job = ReviewJob(
        job_id="j-thread",
        image_path="/tmp/x.png",
        rule_ids=["a"],
        status=JobStatus.AUDITING,
    )
    job.audit_status.text = "pending"
    job.audit_status.annotations = "pending"
    mgr._save_job(job)

    def mark_text():
        mgr._set_audit_track_status(job.job_id, "text", "done")

    def mark_ann():
        mgr._set_audit_track_status(job.job_id, "annotation", "done")

    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = [pool.submit(mark_text), pool.submit(mark_ann)]
        for fut in futs:
            fut.result()

    out = mgr.get_job(job.job_id)
    assert out is not None
    assert out.audit_status.text == "done"
    assert out.audit_status.annotations == "done"
