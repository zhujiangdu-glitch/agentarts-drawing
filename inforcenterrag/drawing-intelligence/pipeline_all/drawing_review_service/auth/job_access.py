"""Job API 访问控制辅助。"""

from __future__ import annotations

import re
import secrets
from pathlib import Path
from typing import List, Optional

from fastapi import HTTPException, Request

from drawing_review_service.auth.ownership import (
    JobCreator,
    can_access_job,
)
from drawing_review_service.auth.session import SessionUser
from drawing_review_service.auth.settings import AuthSettings
from drawing_review_service.jobs.manager import JobManager
from drawing_review_service.models.schemas import ReviewJob

_INTERNAL_TOKEN_HEADER = "X-Review-Internal-Token"
_JOB_ID_IN_PATH = re.compile(r"/jobs/([0-9a-f]{32})(?:/|$)", re.IGNORECASE)


def _is_loopback_client(request: Request) -> bool:
    host = (request.client.host if request.client else "") or ""
    return host in ("127.0.0.1", "::1", "localhost", "testclient")


def bypass_job_ownership(request: Request, settings: AuthSettings) -> bool:
    """本机 eval 互调或 internal token：不做 Job 用户隔离。"""
    if not settings.enabled:
        return True
    expected = (settings.internal_token or "").strip()
    if expected:
        got = (request.headers.get(_INTERNAL_TOKEN_HEADER) or "").strip()
        if got and secrets.compare_digest(got, expected):
            return True
    if settings.allow_loopback_api and _is_loopback_client(request):
        return True
    return False


def session_user(request: Request) -> Optional[SessionUser]:
    return getattr(request.state, "user", None)


def job_creator_from_request(request: Request) -> Optional[JobCreator]:
    user = session_user(request)
    if user is None:
        return None
    creator = JobCreator.from_session_user(user)
    return creator if creator.is_valid() else None


def _access_kwargs(settings: AuthSettings, is_eval_job_fn) -> dict[str, Any]:
    return {
        "auth_enabled": settings.enabled,
        "admin_user_ids": set(settings.admin_user_ids),
        "admin_user_codes": set(settings.admin_user_codes),
        "is_eval_job_fn": is_eval_job_fn,
    }


def user_can_access_job(
    job: ReviewJob,
    user: Optional[SessionUser],
    *,
    settings: AuthSettings,
    is_eval_job_fn,
    bypass_ownership: bool = False,
) -> bool:
    if bypass_ownership:
        return True
    return can_access_job(
        job,
        user,
        auth_enabled=settings.enabled,
        is_eval_job=is_eval_job_fn(job),
        admin_user_ids=set(settings.admin_user_ids),
        admin_user_codes=set(settings.admin_user_codes),
    )


def require_job_access(
    request: Request,
    job_id: str,
    *,
    jobs: JobManager,
    settings: AuthSettings,
    is_eval_job_fn,
) -> ReviewJob:
    bypass = bypass_job_ownership(request, settings)
    job = jobs.get_job(job_id)
    if job is None or not user_can_access_job(
        job,
        session_user(request),
        settings=settings,
        is_eval_job_fn=is_eval_job_fn,
        bypass_ownership=bypass,
    ):
        raise HTTPException(status_code=404, detail="任务不存在")
    return job


def filter_jobs_for_user(
    jobs: List[ReviewJob],
    user: Optional[SessionUser],
    *,
    settings: AuthSettings,
    is_eval_job_fn,
    bypass_ownership: bool = False,
) -> List[ReviewJob]:
    return [
        j
        for j in jobs
        if user_can_access_job(
            j,
            user,
            settings=settings,
            is_eval_job_fn=is_eval_job_fn,
            bypass_ownership=bypass_ownership,
        )
    ]


def job_id_from_serve_path(raw_path: str, *, jobs_dir: Path) -> Optional[str]:
    """从 /api/files 路径解析 job_id（路径在 jobs 目录下时）。"""
    text = str(raw_path or "").replace("\\", "/")
    m = _JOB_ID_IN_PATH.search(f"/{text.strip('/')}")
    if m:
        return m.group(1).lower()
    try:
        resolved = Path(raw_path).expanduser().resolve()
        root = jobs_dir.resolve()
        if root in resolved.parents or resolved == root:
            rel = resolved.relative_to(root)
            if rel.parts:
                candidate = rel.parts[0]
                if len(candidate) == 32 and re.fullmatch(r"[0-9a-f]{32}", candidate, re.I):
                    return candidate.lower()
    except (ValueError, OSError):
        pass
    return None
