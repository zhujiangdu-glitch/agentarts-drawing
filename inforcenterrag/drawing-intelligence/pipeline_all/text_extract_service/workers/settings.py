"""ARQ Worker 配置。"""

from __future__ import annotations

import os

from arq.connections import RedisSettings

from text_extract_service.config import load_config
from text_extract_service.workers.tasks import run_table_extract, run_text_extract


def _redis_settings() -> RedisSettings:
    cfg = load_config()
    url = cfg.redis_url or os.environ.get("REDIS_URL") or "redis://127.0.0.1:6379/2"
    return RedisSettings.from_dsn(url)


class WorkerSettings:
    functions = [run_text_extract, run_table_extract]
    redis_settings = _redis_settings()
    max_jobs = max(1, load_config().arq_max_jobs)
    job_timeout = max(60, load_config().arq_job_timeout_sec)
