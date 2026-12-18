"""审核任务（ReviewJob）用户归属与访问控制。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional, Set

from drawing_review_service.auth.session import SessionUser

# 历史任务无 created_by_user_id 时逻辑归属
SYSTEM_OWNER_ID = "__system__"


@dataclass(frozen=True)
class JobCreator:
    user_id: str
    user_code: str
    user_name: str

    @classmethod
    def from_session_user(cls, user: SessionUser) -> "JobCreator":
        return cls(
            user_id=str(user.user_id or ""),
            user_code=str(user.user_code or ""),
            user_name=str(user.user_name or ""),
        )

    def is_valid(self) -> bool:
        return bool(str(self.user_id or "").strip())


def effective_owner_id(job: Any) -> str:
    uid = str(getattr(job, "created_by_user_id", None) or "").strip()
    return uid or SYSTEM_OWNER_ID


def is_system_owned_job(job: Any) -> bool:
    return effective_owner_id(job) == SYSTEM_OWNER_ID


def is_admin_user(
    user: Optional[SessionUser],
    *,
    admin_user_ids: Set[str],
    admin_user_codes: Set[str],
) -> bool:
    if user is None:
        return False
    uid = str(user.user_id or "").strip()
    code = str(user.user_code or "").strip().lower()
    if uid and uid in admin_user_ids:
        return True
    if code and code in admin_user_codes:
        return True
    return False


def can_access_job(
    job: Any,
    user: Optional[SessionUser],
    *,
    auth_enabled: bool,
    is_eval_job: bool,
    admin_user_ids: Set[str],
    admin_user_codes: Set[str],
) -> bool:
    """是否允许当前用户访问该 Job（读/写/删统一，eval 不做隔离）。"""
    if not auth_enabled:
        return True
    if is_eval_job:
        return True
    owner = effective_owner_id(job)
    if owner == SYSTEM_OWNER_ID:
        return is_admin_user(
            user,
            admin_user_ids=admin_user_ids,
            admin_user_codes=admin_user_codes,
        )
    if user is None or not str(user.user_id or "").strip():
        return False
    return str(user.user_id).strip() == owner


def apply_creator_to_job(job: Any, creator: Optional[JobCreator], *, origin: str) -> None:
    """ui 任务写入创建者；eval 任务不写入（不做用户隔离）。"""
    if str(origin or "ui").strip().lower() == "eval":
        return
    if creator is None or not creator.is_valid():
        return
    job.created_by_user_id = creator.user_id
    job.created_by_user_code = creator.user_code
    job.created_by_user_name = creator.user_name
