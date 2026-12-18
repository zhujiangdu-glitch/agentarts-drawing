"""FastAPI 依赖：当前登录用户。"""

from __future__ import annotations

from typing import Optional

from fastapi import HTTPException, Request

from drawing_review_service.auth.session import SessionUser


def get_current_user(request: Request) -> SessionUser:
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(status_code=401, detail="未登录或会话已过期")
    return user


def get_optional_user(request: Request) -> Optional[SessionUser]:
    return getattr(request.state, "user", None)
