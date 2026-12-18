"""识图 Job 磁盘读写（按轨独立 result 文件）。"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from drawing_review_service.recognition.schemas import (
    RecognitionBatch,
    RecognitionJob,
    RecognitionStatus,
    TrackStatus,
)

def _file_lock():
    import importlib.util
    from pathlib import Path

    mod_path = Path(__file__).resolve().parents[1] / "jobs" / "job_file_lock.py"
    spec = importlib.util.spec_from_file_location("_job_file_lock", mod_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载 {mod_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.atomic_write_text, mod.job_json_lock

_LOCKS: Dict[str, threading.RLock] = {}
_META_NAME = "recognition.json"
_BATCH_DIRNAME = "_batches"


def _lock(recognition_id: str) -> threading.RLock:
    if recognition_id not in _LOCKS:
        _LOCKS[recognition_id] = threading.RLock()
    return _LOCKS[recognition_id]


def job_dir(jobs_root: Path, recognition_id: str) -> Path:
    return jobs_root / recognition_id


def meta_path(jobs_root: Path, recognition_id: str) -> Path:
    return job_dir(jobs_root, recognition_id) / _META_NAME


def track_result_path(jobs_root: Path, recognition_id: str, track: str) -> Path:
    return job_dir(jobs_root, recognition_id) / "tracks" / track / "result.json"


def load_job(jobs_root: Path, recognition_id: str) -> Optional[RecognitionJob]:
    p = meta_path(jobs_root, recognition_id)
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return RecognitionJob.from_dict(data)
    except Exception:
        return None


def _write_meta(jobs_root: Path, job: RecognitionJob) -> None:
    atomic_write_text, _ = _file_lock()
    atomic_write_text(
        meta_path(jobs_root, job.recognition_id),
        json.dumps(job.to_dict(), ensure_ascii=False, indent=2),
    )


def save_job(jobs_root: Path, job: RecognitionJob) -> None:
    d = job_dir(jobs_root, job.recognition_id)
    d.mkdir(parents=True, exist_ok=True)
    _, job_json_lock = _file_lock()
    with job_json_lock(d):
        with _lock(job.recognition_id):
            _write_meta(jobs_root, job)


def claim_track_running(jobs_root: Path, recognition_id: str, track: str) -> bool:
    """跨进程抢占本轨执行权。若轨已 done/failed/running 则返回 False（跳过重复执行）。"""
    d = job_dir(jobs_root, recognition_id)
    _, job_json_lock = _file_lock()
    with job_json_lock(d):
        with _lock(recognition_id):
            job = load_job(jobs_root, recognition_id)
            if job is None or track not in job.requested_tracks:
                return False
            st = job.tracks.get(track, TrackStatus.PENDING.value)
            if st in (
                TrackStatus.DONE.value,
                TrackStatus.FAILED.value,
                TrackStatus.RUNNING.value,
            ):
                return False
            job.tracks[track] = TrackStatus.RUNNING.value
            job.status = RecognitionStatus.RUNNING
            _write_meta(jobs_root, job)
            return True


def write_track_result(
    jobs_root: Path,
    recognition_id: str,
    track: str,
    *,
    status: TrackStatus,
    payload: Dict[str, Any],
    error: str = "",
) -> None:
    """先落盘 result.json，再更新 meta 中该轨状态。"""
    d = job_dir(jobs_root, recognition_id)
    out_dir = d / "tracks" / track
    out_dir.mkdir(parents=True, exist_ok=True)
    result = {
        "track": track,
        "status": status.value,
        "error": error,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "payload": payload,
    }
    out_path = track_result_path(jobs_root, recognition_id, track)
    atomic_write_text, job_json_lock = _file_lock()
    with job_json_lock(d):
        with _lock(recognition_id):
            atomic_write_text(out_path, json.dumps(result, ensure_ascii=False, indent=2))
            job = load_job(jobs_root, recognition_id)
            if job is None:
                return
            job.tracks[track] = status.value
            job.track_errors[track] = error
            _write_meta(jobs_root, job)


def refresh_and_save_status(jobs_root: Path, recognition_id: str) -> None:
    """所有 requested 轨 settled 后刷新任务顶层 status。"""
    d = job_dir(jobs_root, recognition_id)

    def _settled(st: str) -> bool:
        return st in (TrackStatus.DONE.value, TrackStatus.FAILED.value, TrackStatus.SKIPPED.value)

    _, job_json_lock = _file_lock()
    with job_json_lock(d):
        with _lock(recognition_id):
            job = load_job(jobs_root, recognition_id)
            if job is None:
                return
            for t in job.requested_tracks:
                if t not in job.tracks:
                    job.tracks[t] = TrackStatus.PENDING.value
            if not all(_settled(job.tracks.get(t, TrackStatus.PENDING.value)) for t in job.requested_tracks):
                job.status = RecognitionStatus.RUNNING
            elif any(job.tracks.get(t) == TrackStatus.FAILED.value for t in job.requested_tracks):
                job.status = RecognitionStatus.FAILED
            else:
                job.status = RecognitionStatus.COMPLETED
            _write_meta(jobs_root, job)


def read_track_result(jobs_root: Path, recognition_id: str, track: str) -> Optional[Dict[str, Any]]:
    p = track_result_path(jobs_root, recognition_id, track)
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def track_result_ready(jobs_root: Path, recognition_id: str, track: str) -> bool:
    data = read_track_result(jobs_root, recognition_id, track)
    if not data:
        return False
    st = str(data.get("status") or "")
    return st in (TrackStatus.DONE.value, TrackStatus.FAILED.value)


def batches_dir(jobs_root: Path) -> Path:
    return jobs_root / _BATCH_DIRNAME


def batch_meta_path(jobs_root: Path, batch_id: str) -> Path:
    return batches_dir(jobs_root) / f"{batch_id}.json"


def load_batch(jobs_root: Path, batch_id: str) -> Optional[RecognitionBatch]:
    p = batch_meta_path(jobs_root, batch_id)
    if not p.is_file():
        return None
    try:
        return RecognitionBatch.from_dict(json.loads(p.read_text(encoding="utf-8")))
    except Exception:
        return None


def save_batch(jobs_root: Path, batch: RecognitionBatch) -> None:
    d = batches_dir(jobs_root)
    d.mkdir(parents=True, exist_ok=True)
    atomic_write_text, _ = _file_lock()
    atomic_write_text(
        batch_meta_path(jobs_root, batch.batch_id),
        json.dumps(batch.to_dict(), ensure_ascii=False, indent=2),
    )
