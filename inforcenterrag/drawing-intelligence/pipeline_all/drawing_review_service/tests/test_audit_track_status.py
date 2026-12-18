"""分轨审核状态：并发更新不应互相覆盖。"""

from concurrent.futures import ThreadPoolExecutor

from drawing_review_service.jobs.manager import JobManager
from drawing_review_service.models.schemas import JobStatus, ReviewJob


class _Stub(JobManager):
    def __init__(self):
        self.store: dict[str, ReviewJob] = {}
        self._locks = {}

    def get_job(self, job_id: str):
        return self.store.get(job_id)

    def _save_job(self, job):  # type: ignore[override]
        self.store[job.job_id] = job

    def _set_audit_track_status(  # type: ignore[override]
        self,
        job_id: str,
        track: str,
        status: str,
        *,
        error: str = "",
    ):
        """内存 stub：不走磁盘文件锁。"""
        with self._lock(job_id):
            job = self.get_job(job_id)
            if job is None:
                raise KeyError(f"任务不存在: {job_id}")
            if track == "text":
                job.audit_status.text = status
                job.audit_status.text_error = error
            elif track == "annotation":
                job.audit_status.annotations = status
                job.audit_status.annotations_error = error
            else:
                raise ValueError(f"未知 track: {track}")
            self._save_job(job)
            return job


def _job() -> ReviewJob:
    return ReviewJob(
        job_id="j1",
        image_path="/tmp/x.png",
        rule_ids=["a"],
        status=JobStatus.AUDITING,
    )


def test_set_audit_track_status_merges_both_tracks():
    mgr = _Stub()
    job = _job()
    job.audit_status.text = "pending"
    job.audit_status.annotations = "pending"
    mgr.store[job.job_id] = job

    mgr._set_audit_track_status(job.job_id, "text", "done")
    mgr._set_audit_track_status(job.job_id, "annotation", "done")

    out = mgr.get_job(job.job_id)
    assert out is not None
    assert out.audit_status.text == "done"
    assert out.audit_status.annotations == "done"


def test_set_audit_track_status_parallel_tracks():
    mgr = _Stub()
    job = _job()
    job.audit_status.text = "pending"
    job.audit_status.annotations = "pending"
    mgr.store[job.job_id] = job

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
