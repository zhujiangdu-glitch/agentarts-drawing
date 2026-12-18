"""ARQ Worker 配置。"""

from __future__ import annotations

import logging
import os

from arq.connections import RedisSettings

from dimension_service.config import load_config
from dimension_service.modules.model_runtime import warmup_symbol
from dimension_service.utils.logging_setup import setup_logging_from_config
from dimension_service.workers.tasks import run_dimension_extract

logger = logging.getLogger(__name__)


def _queue(cfg) -> dict:
    return (cfg.raw or {}).get("queue") or {}


def dimension_redis_url(cfg=None) -> str:
    from pipeline_shared.redis_config import resolve_queue_redis_url

    cfg = cfg or load_config()
    return resolve_queue_redis_url(cfg.raw, env_keys=("REDIS_URL",), default_db=3)


def _redis_settings() -> RedisSettings:
    return RedisSettings.from_dsn(dimension_redis_url())


async def worker_startup(ctx: dict) -> None:
    cfg = load_config()
    setup_logging_from_config(cfg)
    try:
        warmup_symbol(cfg)
        logger.info("Worker 启动：GPU 预热已跳过（推理在 AI 模型服务）")
    except Exception:
        logger.exception("Worker 启动：symbol 预热失败")


class WorkerSettings:
    functions = [run_dimension_extract]
    on_startup = worker_startup
    redis_settings = _redis_settings()
    max_jobs = max(1, int(_queue(load_config()).get("max_jobs") or 1))
    job_timeout = max(60, int(_queue(load_config()).get("job_timeout_sec") or 3600))
