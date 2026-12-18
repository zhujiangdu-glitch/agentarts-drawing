"""LLM/VLM HTTP 重试策略（限流 429 等）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict


@dataclass(frozen=True)
class ApiRetryConfig:
    """OpenAI 兼容接口遇限流时的重试参数。"""

    max_attempts: int = 8
    interval_sec: float = 5.0
    max_interval_sec: float = 60.0
    exponential_backoff: bool = False
    rotate_token_on_retry: bool = True

    @classmethod
    def from_dict(cls, data: Dict[str, Any] | None, *, fallback: "ApiRetryConfig | None" = None) -> "ApiRetryConfig":
        base = fallback or cls()
        if not data:
            return base
        return cls(
            max_attempts=max(1, int(data.get("max_attempts") or base.max_attempts)),
            interval_sec=max(0.5, float(data.get("interval_sec") or base.interval_sec)),
            max_interval_sec=max(1.0, float(data.get("max_interval_sec") or base.max_interval_sec)),
            exponential_backoff=bool(data.get("exponential_backoff", base.exponential_backoff)),
            rotate_token_on_retry=bool(data.get("rotate_token_on_retry", base.rotate_token_on_retry)),
        )
