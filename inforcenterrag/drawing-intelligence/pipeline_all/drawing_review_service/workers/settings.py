"""ARQ Worker 配置：``arq drawing_review_service.workers.settings.WorkerSettings``。"""

from __future__ import annotations

import os

from arq.connections import RedisSettings

from drawing_review_service.config import load_config
from drawing_review_service.workers.tasks import (
    run_audit_only,
    run_audit_track,
    run_parse_and_audit,
    run_parse_and_audit_track,
)


def _redis_settings() -> RedisSettings:
    cfg = load_config()
    url = cfg.redis_url or os.environ.get("REDIS_URL") or "redis://127.0.0.1:6379/1"
    return RedisSettings.from_dsn(url)


class WorkerSettings:
    functions = [
        run_parse_and_audit_track,
        run_audit_track,
        run_parse_and_audit,
        run_audit_only,
    ]
    redis_settings = _redis_settings()
    max_jobs = max(1, load_config().arq_max_jobs)
    job_timeout = max(60, load_config().arq_job_timeout_sec)
