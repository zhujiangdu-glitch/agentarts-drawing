"""AuthMiddleware：本机 /api 与内部 token 放行。"""

from __future__ import annotations

import sys
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from drawing_review_service.auth.middleware import AuthMiddleware
from drawing_review_service.auth.session import SessionStore
from drawing_review_service.auth.settings import AuthSettings


class _FakeStore(SessionStore):
    def __init__(self) -> None:  # noqa: D107
        pass

    def get(self, session_id: str):  # type: ignore[override]
        return None


def _app(settings: AuthSettings) -> TestClient:
    app = FastAPI()

    @app.get("/api/ping")
    def ping():
        return {"ok": True}

    @app.get("/secret")
    def secret():
        return {"ok": True}

    app.add_middleware(AuthMiddleware, settings=settings, session_store=_FakeStore())
    return TestClient(app)


def test_loopback_api_allowed():
    client = _app(
        AuthSettings(enabled=True, allow_loopback_api=True, internal_token="")
    )
    r = client.get("/api/ping")
    assert r.status_code == 200
    assert r.json()["ok"] is True


def test_page_still_redirects_without_cookie():
    client = _app(
        AuthSettings(enabled=True, allow_loopback_api=True, internal_token="")
    )
    r = client.get("/secret", follow_redirects=False)
    assert r.status_code == 302
    assert "/login" in r.headers.get("location", "")


def test_internal_token_allows_api():
    client = _app(
        AuthSettings(
            enabled=True,
            allow_loopback_api=False,
            internal_token="secret-token",
        )
    )
    r = client.get("/api/ping")
    assert r.status_code == 401
    r2 = client.get("/api/ping", headers={"X-Review-Internal-Token": "secret-token"})
    assert r2.status_code == 200
