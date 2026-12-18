"""重新审核：成功后才替换正式报告；失败/中断保留旧报告。"""

from drawing_review_service.jobs.manager import JobManager
from drawing_review_service.models.schemas import (
    AuditResult,
    JobStatus,
    ReviewJob,
    ReviewReport,
)


def _result(rule_id: str, status: str = "PASS") -> AuditResult:
    return AuditResult(
        rule_id=rule_id,
        rule_name=rule_id,
        rule_type="TEXT_AREA",
        target="title_block",
        severity="ERROR",
        audit_status=status,  # type: ignore[arg-type]
    )


def _old_report() -> ReviewReport:
    return ReviewReport(
        overall_status="FAIL",
        results=[_result("a", "FAIL"), _result("b", "PASS")],
        summary={"total_rules": 2, "passed": 1, "failed": 1},
    )


class _Stub(JobManager):
    def __init__(self):
        self.saved = None

    def _save_job(self, job):  # type: ignore[override]
        self.saved = job


def test_merge_reports_keeps_unselected_when_not_rerun():
    """首次审核双轨仍按 rule_id 合并。"""
    mgr = JobManager.__new__(JobManager)
    existing = _old_report()
    merged = mgr._merge_reports(existing, [_result("a", "PASS")])
    ids = {r.rule_id for r in merged.results}
    assert ids == {"a", "b"}
    assert next(r.audit_status for r in merged.results if r.rule_id == "a") == "PASS"


def test_begin_rerun_keeps_old_report():
    job = ReviewJob(
        job_id="j1",
        image_path="/tmp/x.png",
        rule_ids=["a", "b"],
        package_ids=["pkg_old"],
        status=JobStatus.DONE,
        report=_old_report(),
    )
    mgr = _Stub()
    out = mgr._begin_rerun(job, ["a"], package_ids=["pkg_new"])
    assert out.report is not None
    assert {r.rule_id for r in out.report.results} == {"a", "b"}
    assert out.rule_ids == ["a", "b"]
    assert out.package_ids == ["pkg_old"]
    assert out.pending_rule_ids == ["a"]
    assert out.pending_package_ids == ["pkg_new"]
    assert out.pending_report is not None
    assert out.pending_report.results == []

    keep = ReviewJob(
        job_id="j2",
        image_path="/tmp/x.png",
        rule_ids=["a"],
        package_ids=["pkg_old"],
        status=JobStatus.DONE,
        report=_old_report(),
    )
    kept = mgr._begin_rerun(keep, ["a"])
    assert kept.pending_package_ids == ["pkg_old"]


def test_commit_pending_rerun_replaces_report():
    job = ReviewJob(
        job_id="j1",
        image_path="/tmp/x.png",
        rule_ids=["a", "b"],
        package_ids=["pkg_old"],
        status=JobStatus.DONE,
        report=_old_report(),
        pending_rule_ids=["a"],
        pending_package_ids=["pkg_new"],
        pending_report=ReviewReport(
            overall_status="PASS",
            results=[_result("a", "PASS")],
            summary={"total_rules": 1, "passed": 1, "failed": 0},
        ),
    )
    mgr = _Stub()
    mgr._commit_pending_rerun(job)
    assert job.rule_ids == ["a"]
    assert job.package_ids == ["pkg_new"]
    assert [r.rule_id for r in (job.report.results if job.report else [])] == ["a"]
    assert job.pending_rule_ids == []
    assert job.pending_package_ids == []
    assert job.pending_report is None


def test_discard_pending_rerun_keeps_old_report():
    job = ReviewJob(
        job_id="j1",
        image_path="/tmp/x.png",
        rule_ids=["a", "b"],
        package_ids=["pkg_old"],
        status=JobStatus.DONE,
        report=_old_report(),
        pending_rule_ids=["a"],
        pending_package_ids=["pkg_new"],
        pending_report=ReviewReport(
            overall_status="PASS",
            results=[_result("a", "PASS")],
            summary={"total_rules": 1, "passed": 1, "failed": 0},
        ),
    )
    mgr = _Stub()
    mgr._discard_pending_rerun(job)
    assert job.rule_ids == ["a", "b"]
    assert job.package_ids == ["pkg_old"]
    assert {r.rule_id for r in (job.report.results if job.report else [])} == {"a", "b"}
    assert job.pending_rule_ids == []
    assert job.pending_package_ids == []
    assert job.pending_report is None
