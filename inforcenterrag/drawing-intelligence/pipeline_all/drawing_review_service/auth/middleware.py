"""登录鉴权中间件。"""

from __future__ import annotations

import secrets
from typing import Callable, Optional
from urllib.parse import quote

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response

from drawing_review_service.auth.session import SessionStore, SessionUser
from drawing_review_service.auth.settings import AuthSettings
from drawing_review_service.recognition.public_access import public_recognition_id

_INTERNAL_TOKEN_HEADER = "X-Review-Internal-Token"


def _recognition_public_request(path: str, method: str, recognition_id: str) -> bool:
    if method.upper() != "GET":
        return False
    rid = recognition_id.lower()
    if path.rstrip("/") == f"/recognize_agent/{rid}":
        return True
    if path.rstrip("/") == f"/api/recognize/{rid}/viewer":
        return True
    if path == "/api/files":
        return True
    return False


def _is_public_path(path: str, method: str) -> bool:
    if path == "/health":
        return True
    if path.startswith("/static/"):
        return True
    if path in ("/login", "/docs", "/openapi.json", "/redoc"):
        return True
    if path == "/api/auth/login" and method.upper() == "POST":
        return True
    return False


def _is_loopback_client(request: Request) -> bool:
    host = (request.client.host if request.client else "") or ""
    return host in ("127.0.0.1", "::1", "localhost", "testclient")


def _internal_token_ok(request: Request, settings: AuthSettings) -> bool:
    expected = (settings.internal_token or "").strip()
    if not expected:
        return False
    got = (request.headers.get(_INTERNAL_TOKEN_HEADER) or "").strip()
    if not got:
        return False
    return secrets.compare_digest(got, expected)


class AuthMiddleware(BaseHTTPMiddleware):
    def __init__(
        self,
        app: Callable,
        *,
        settings: AuthSettings,
        session_store: SessionStore,
    ) -> None:
        super().__init__(app)
        self._settings = settings
        self._session_store = session_store

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        if not self._settings.enabled:
            return await call_next(request)

        path = request.url.path
        method = request.method.upper()

        pub_rid = public_recognition_id(request)
        if pub_rid:
            request.state.recognition_public_id = pub_rid
            if _recognition_public_request(path, method, pub_rid):
                return await call_next(request)

        if _is_public_path(path, method):
            if path == "/login":
                user = self._load_user(request)
                if user is not None:
                    next_path = request.query_params.get("next") or "/"
                    return RedirectResponse(url=next_path, status_code=302)
            return await call_next(request)

        # 服务互调：内部 token，或本机 loopback 调 /api（eval:8091 → gateway:8080）
        if _internal_token_ok(request, self._settings):
            return await call_next(request)
        if (
            self._settings.allow_loopback_api
            and path.startswith("/api/")
            and _is_loopback_client(request)
        ):
            return await call_next(request)

        user = self._load_user(request)
        if user is None:
            if path.startswith("/api/"):
                return JSONResponse(
                    status_code=401,
                    content={"detail": "未登录或会话已过期", "code": "unauthorized"},
                )
            next_url = quote(path, safe="")
            return RedirectResponse(url=f"/login?next={next_url}", status_code=302)

        request.state.user = user
        return await call_next(request)

    def _load_user(self, request: Request) -> Optional[SessionUser]:
        session_id = request.cookies.get(self._settings.cookie_name, "")
        if not session_id:
            return None
        record = self._session_store.get(session_id)
        if record is None:
            return None
        request.state.session_id = session_id
        return record.user
