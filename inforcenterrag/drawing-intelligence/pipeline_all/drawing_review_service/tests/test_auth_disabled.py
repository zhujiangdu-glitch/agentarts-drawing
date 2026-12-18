"""login.enabled=false：勿因 /api/auth/me 401 把用户踢回登录页。"""

from __future__ import annotations

import sys
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from drawing_review_service.auth.routes import create_auth_router
from drawing_review_service.auth.session import SessionStore
from drawing_review_service.auth.settings import AuthSettings


class _FakeStore(SessionStore):
    def __init__(self) -> None:  # noqa: D107
        pass

    def get(self, session_id: str):  # type: ignore[override]
        return None


def test_auth_me_ok_when_disabled(tmp_path: Path):
    web = tmp_path / "web"
    web.mkdir()
    (web / "login.html").write_text("<html>login</html>", encoding="utf-8")
    settings = AuthSettings(enabled=False)
    app = FastAPI()
    app.include_router(
        create_auth_router(settings=settings, session_store=_FakeStore(), web_dir=web)
    )
    client = TestClient(app)
    r = client.get("/api/auth/me")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["auth_enabled"] is False
    assert body["user"]["user_code"] == "local"


def test_login_page_redirects_when_disabled(tmp_path: Path):
    web = tmp_path / "web"
    web.mkdir()
    (web / "login.html").write_text("<html>login</html>", encoding="utf-8")
    settings = AuthSettings(enabled=False)
    app = FastAPI()
    app.include_router(
        create_auth_router(settings=settings, session_store=_FakeStore(), web_dir=web)
    )
    client = TestClient(app)
    r = client.get("/login", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers.get("location") == "/"
