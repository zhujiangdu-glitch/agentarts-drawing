"""识图专用 ARQ Worker：``python -m drawing_review_service.recognition``。"""

from __future__ import annotations

import os

from arq.connections import RedisSettings

from drawing_review_service.config import load_config
from drawing_review_service.recognition.worker_tasks import run_recognition_track

_cfg = load_config()


def _redis_settings() -> RedisSettings:
    url = _cfg.redis_url or os.environ.get("REDIS_URL") or "redis://127.0.0.1:6379/1"
    return RedisSettings.from_dsn(url)


class RecognitionWorkerSettings:
    functions = [run_recognition_track]
    redis_settings = _redis_settings()
    queue_name = _cfg.recognition_queue_name or "recognition:queue"
    max_jobs = max(1, _cfg.recognition_max_jobs)
    job_timeout = max(60, _cfg.recognition_job_timeout_sec)
