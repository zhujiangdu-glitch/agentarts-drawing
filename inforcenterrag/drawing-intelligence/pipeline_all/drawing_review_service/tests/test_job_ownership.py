"""ReviewJob 用户归属与访问控制单元测试。"""

from __future__ import annotations

from drawing_review_service.auth.ownership import (
    SYSTEM_OWNER_ID,
    JobCreator,
    apply_creator_to_job,
    can_access_job,
    effective_owner_id,
    is_admin_user,
)
from drawing_review_service.auth.session import SessionUser
from drawing_review_service.models.schemas import ReviewJob, JobStatus


def _job(**kwargs) -> ReviewJob:
    base = dict(
        job_id="a" * 32,
        image_path="/tmp/x.png",
        rule_ids=["r1"],
        status=JobStatus.DONE,
    )
    base.update(kwargs)
    return ReviewJob(**base)


def test_effective_owner_id_empty_is_system():
    job = _job(created_by_user_id="")
    assert effective_owner_id(job) == SYSTEM_OWNER_ID


def test_ui_job_gets_creator():
    job = _job()
    creator = JobCreator(user_id="E001", user_code="alice", user_name="Alice")
    apply_creator_to_job(job, creator, origin="ui")
    assert job.created_by_user_id == "E001"
    assert job.created_by_user_code == "alice"
    assert job.created_by_user_name == "Alice"


def test_eval_job_skips_creator():
    job = _job()
    creator = JobCreator(user_id="E001", user_code="alice", user_name="Alice")
    apply_creator_to_job(job, creator, origin="eval")
    assert job.created_by_user_id == ""


def test_owner_can_access_own_job():
    job = _job(created_by_user_id="E001")
    user = SessionUser(user_id="E001", user_code="alice", user_name="Alice")
    assert can_access_job(
        job,
        user,
        auth_enabled=True,
        is_eval_job=False,
        admin_user_ids=set(),
        admin_user_codes=set(),
    )


def test_user_cannot_access_others_job():
    job = _job(created_by_user_id="E002")
    user = SessionUser(user_id="E001", user_code="alice", user_name="Alice")
    assert not can_access_job(
        job,
        user,
        auth_enabled=True,
        is_eval_job=False,
        admin_user_ids=set(),
        admin_user_codes=set(),
    )


def test_admin_can_access_system_job():
    job = _job(created_by_user_id="")
    admin = SessionUser(user_id="ADM", user_code="admin", user_name="Admin")
    assert is_admin_user(admin, admin_user_ids={"ADM"}, admin_user_codes=set())
    assert can_access_job(
        job,
        admin,
        auth_enabled=True,
        is_eval_job=False,
        admin_user_ids={"ADM"},
        admin_user_codes=set(),
    )


def test_regular_user_cannot_access_system_job():
    job = _job(created_by_user_id="")
    user = SessionUser(user_id="E001", user_code="alice", user_name="Alice")
    assert not can_access_job(
        job,
        user,
        auth_enabled=True,
        is_eval_job=False,
        admin_user_ids={"ADM"},
        admin_user_codes=set(),
    )


def test_eval_job_bypasses_isolation():
    job = _job(created_by_user_id="", origin="eval")
    user = SessionUser(user_id="E001", user_code="alice", user_name="Alice")
    assert can_access_job(
        job,
        user,
        auth_enabled=True,
        is_eval_job=True,
        admin_user_ids=set(),
        admin_user_codes=set(),
    )
