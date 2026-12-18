"""Redis Session 存储。"""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import redis

from drawing_review_service.auth.settings import AuthSettings


@dataclass
class SessionUser:
    user_id: str
    user_code: str
    user_name: str
    state_id: str = ""
    company_id: str = ""
    language: str = "zhs"
    is_read_only: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SessionUser":
        return cls(
            user_id=str(data.get("user_id") or ""),
            user_code=str(data.get("user_code") or ""),
            user_name=str(data.get("user_name") or ""),
            state_id=str(data.get("state_id") or ""),
            company_id=str(data.get("company_id") or ""),
            language=str(data.get("language") or "zhs"),
            is_read_only=bool(data.get("is_read_only")),
        )

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "user_id": self.user_id,
            "user_code": self.user_code,
            "user_name": self.user_name,
            "state_id": self.state_id,
            "company_id": self.company_id,
            "language": self.language,
            "is_read_only": self.is_read_only,
        }


@dataclass
class SessionRecord:
    session_id: str
    user: SessionUser
    login_at: str
    expires_at: str

    def to_json(self) -> str:
        return json.dumps(
            {
                "session_id": self.session_id,
                "user": asdict(self.user),
                "login_at": self.login_at,
                "expires_at": self.expires_at,
            },
            ensure_ascii=False,
        )

    @classmethod
    def from_json(cls, session_id: str, raw: str) -> "SessionRecord":
        data = json.loads(raw)
        user_data = data.get("user") if isinstance(data.get("user"), dict) else {}
        return cls(
            session_id=session_id,
            user=SessionUser.from_dict(user_data),
            login_at=str(data.get("login_at") or ""),
            expires_at=str(data.get("expires_at") or ""),
        )


class SessionStore:
    def __init__(self, settings: AuthSettings) -> None:
        self._settings = settings
        self._redis = redis.Redis.from_url(settings.redis_url, decode_responses=True)

    def _key(self, session_id: str) -> str:
        return f"{self._settings.redis_key_prefix}{session_id}"

    def create(self, user: SessionUser) -> SessionRecord:
        session_id = uuid.uuid4().hex
        now = datetime.now(timezone.utc)
        ttl = self._settings.session_ttl_seconds
        record = SessionRecord(
            session_id=session_id,
            user=user,
            login_at=now.isoformat(),
            expires_at=(now + timedelta(seconds=ttl)).isoformat(),
        )
        self._redis.setex(self._key(session_id), ttl, record.to_json())
        return record

    def get(self, session_id: str) -> Optional[SessionRecord]:
        if not session_id:
            return None
        raw = self._redis.get(self._key(session_id))
        if not raw:
            return None
        try:
            record = SessionRecord.from_json(session_id, raw)
        except (json.JSONDecodeError, TypeError, ValueError):
            self.delete(session_id)
            return None
        self._redis.expire(self._key(session_id), self._settings.session_ttl_seconds)
        return record

    def delete(self, session_id: str) -> None:
        if session_id:
            self._redis.delete(self._key(session_id))
