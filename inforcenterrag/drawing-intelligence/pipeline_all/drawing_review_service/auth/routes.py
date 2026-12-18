"""登录相关 HTTP 路由。"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field

from icplogin.auth import LoginError, authenticate
from icplogin.config import set_config
from drawing_review_service.auth.deps import get_current_user, get_optional_user
from drawing_review_service.auth.config import load_login_config
from drawing_review_service.auth.session import SessionStore, SessionUser
from drawing_review_service.auth.settings import AuthSettings

router = APIRouter(tags=["auth"])

# login.enabled=false 时前端仍会调 /api/auth/me；返回本机占位用户，避免 401 踢回登录页
_LOCAL_USER = SessionUser(
    user_id="local",
    user_code="local",
    user_name="本机用户",
)


class LoginRequest(BaseModel):
    usercode: str = Field(default="", description="用户编号 ECODE")
    password: str = Field(default="", description="明文密码")
    user_code: Optional[str] = Field(default=None, description="兼容字段")
    username: Optional[str] = Field(default=None, description="兼容字段")


def _resolve_usercode(body: LoginRequest) -> str:
    for value in (body.usercode, body.user_code, body.username):
        if value and str(value).strip():
            return str(value).strip()
    return ""


def _cookie_kwargs(settings: AuthSettings) -> Dict[str, Any]:
    return {
        "httponly": True,
        "secure": settings.cookie_secure,
        "samesite": settings.cookie_samesite,
        "path": "/",
        "max_age": settings.session_ttl_seconds,
    }


def create_auth_router(
    *,
    settings: AuthSettings,
    session_store: SessionStore,
    web_dir,
) -> APIRouter:
    @router.get("/login", response_class=HTMLResponse, include_in_schema=False)
    def login_page() -> Response:
        if not settings.enabled:
            return RedirectResponse(url="/", status_code=302)
        html_path = web_dir / "login.html"
        if not html_path.is_file():
            raise HTTPException(status_code=404, detail="登录页未找到")
        return HTMLResponse(html_path.read_text(encoding="utf-8"))

    @router.post("/api/auth/login")
    def auth_login(body: LoginRequest, response: Response) -> Dict[str, Any]:
        if not settings.enabled:
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "auth_disabled",
                    "message": "当前未启用登录（login.enabled=false），请直接访问首页。",
                },
            )
        user_code = _resolve_usercode(body)
        try:
            set_config(load_login_config())
            result = authenticate(
                user_code,
                body.password,
                check_lic=False,
                config_path=None,
            )
        except LoginError as ex:
            status = 500 if ex.code in ("db_error", "license_sdk_missing") else 401
            raise HTTPException(
                status_code=status,
                detail={"code": ex.code, "message": ex.message},
            ) from ex
        except Exception as ex:
            raise HTTPException(
                status_code=500,
                detail={"code": "server_error", "message": f"登录校验异常：{ex}"},
            ) from ex

        user_data = result.user or {}
        session_user = SessionUser.from_dict(user_data)
        record = session_store.create(session_user)
        response.set_cookie(
            settings.cookie_name,
            record.session_id,
            **_cookie_kwargs(settings),
        )
        return {
            "ok": True,
            "code": "ok",
            "message": "登录成功",
            "user": session_user.to_public_dict(),
        }

    @router.post("/api/auth/logout")
    def auth_logout(request: Request, response: Response) -> Dict[str, bool]:
        session_id = getattr(request.state, "session_id", None) or request.cookies.get(
            settings.cookie_name, ""
        )
        if session_id:
            session_store.delete(session_id)
        response.delete_cookie(settings.cookie_name, path="/")
        return {"ok": True}

    @router.get("/api/auth/me")
    def auth_me(request: Request) -> Dict[str, Any]:
        if not settings.enabled:
            user = get_optional_user(request) or _LOCAL_USER
            return {
                "ok": True,
                "auth_enabled": False,
                "user": user.to_public_dict(),
            }
        user = get_current_user(request)
        return {"ok": True, "auth_enabled": True, "user": user.to_public_dict()}

    return router
