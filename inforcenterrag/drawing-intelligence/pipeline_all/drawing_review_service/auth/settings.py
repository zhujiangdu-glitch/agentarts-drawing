"""从 login.yaml 读取登录与会话配置。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional

from drawing_review_service.auth.config import (
    _CONFIG_DIR,
    load_login_config,
    resolve_login_config_path,
)


@dataclass(frozen=True)
class AuthSettings:
    enabled: bool = True
    session_ttl_hours: float = 8.0
    cookie_name: str = "review_sid"
    cookie_secure: bool = False
    cookie_samesite: str = "lax"
    redis_url: str = "redis://127.0.0.1:6379/1"
    redis_key_prefix: str = "auth:session:"
    login_config_path: Optional[str] = None
    admin_user_ids: frozenset[str] = frozenset()
    admin_user_codes: frozenset[str] = frozenset()
    # 本机服务互调（如 eval→gateway）免 cookie；外网浏览器仍须登录
    allow_loopback_api: bool = True
    # 非本机服务互调时使用；请求头 X-Review-Internal-Token
    internal_token: str = ""

    @property
    def session_ttl_seconds(self) -> int:
        return max(60, int(self.session_ttl_hours * 3600))


def load_auth_settings(*, redis_url: str = "") -> AuthSettings:
    """加载登录配置；``redis_url`` 来自 gateway queue 配置。"""
    cfg = load_login_config()
    try:
        cfg_path = str(resolve_login_config_path())
    except FileNotFoundError:
        cfg_path = str(_CONFIG_DIR / "login.yaml")
    login_cfg = cfg.get("login") if isinstance(cfg.get("login"), dict) else {}

    env_token = (os.environ.get("REVIEW_INTERNAL_TOKEN") or "").strip()
    yaml_token = str(login_cfg.get("internal_token") or "").strip()
    admin_ids = {
        str(x).strip()
        for x in (login_cfg.get("admin_user_ids") or [])
        if str(x).strip()
    }
    admin_codes = {
        str(x).strip().lower()
        for x in (login_cfg.get("admin_user_codes") or [])
        if str(x).strip()
    }

    return AuthSettings(
        enabled=bool(login_cfg.get("enabled", True)),
        session_ttl_hours=float(login_cfg.get("session_ttl_hours", 8)),
        cookie_name=str(login_cfg.get("cookie_name") or "review_sid"),
        cookie_secure=bool(login_cfg.get("cookie_secure", False)),
        cookie_samesite=str(login_cfg.get("cookie_samesite") or "lax").lower(),
        redis_url=(redis_url or str(login_cfg.get("redis_url") or "redis://127.0.0.1:6379/1")).strip(),
        redis_key_prefix=str(login_cfg.get("redis_key_prefix") or "auth:session:"),
        login_config_path=cfg_path,
        allow_loopback_api=bool(login_cfg.get("allow_loopback_api", True)),
        internal_token=env_token or yaml_token,
        admin_user_ids=frozenset(admin_ids),
        admin_user_codes=frozenset(admin_codes),
    )
