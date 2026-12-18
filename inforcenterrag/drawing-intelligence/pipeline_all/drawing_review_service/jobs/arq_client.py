"""ARQ 入队：API 进程（同步）把任务丢进 Redis，由 worker 进程执行。

分轨任务：``run_parse_and_audit_track`` / ``run_audit_track`` —— 文本与标注各占独立
Worker 槽位，避免「文本审完仍占用同一 Worker 等标注」。
"""

from __future__ import annotations

import asyncio
import logging
from typing import List

logger = logging.getLogger(__name__)


async def _enqueue(redis_url: str, func_name: str, *args: object) -> None:
    from arq import create_pool
    from arq.connections import RedisSettings

    pool = await create_pool(RedisSettings.from_dsn(redis_url))
    try:
        await pool.enqueue_job(func_name, *args)
    finally:
        await pool.close()


def _run_async(coro) -> None:
    """FastAPI 同步路由里调用 async 入队。"""
    asyncio.run(coro)


def enqueue_parse_and_audit_track(
    redis_url: str, job_id: str, track: str, rule_ids: List[str]
) -> None:
    """单轨：解析 +（若有规则）审核。"""
    logger.info("入队「分轨解析+审核」job_id=%s track=%s", job_id, track)
    _run_async(
        _enqueue(redis_url, "run_parse_and_audit_track", job_id, track, list(rule_ids))
    )


def enqueue_audit_track(
    redis_url: str, job_id: str, track: str, rule_ids: List[str]
) -> None:
    """单轨：仅审核（等待该轨解析终态后执行）。"""
    logger.info("入队「分轨仅审核」job_id=%s track=%s", job_id, track)
    _run_async(_enqueue(redis_url, "run_audit_track", job_id, track, list(rule_ids)))


def enqueue_parse_and_audit(redis_url: str, job_id: str, rule_ids: List[str]) -> None:
    """兼容旧名：由 Worker 再拆成各轨入队（或本进程已改为直接 enqueue_track）。"""
    logger.info("入队「解析+审核」(兼容入口，将在 Worker 内分轨) job_id=%s", job_id)
    _run_async(_enqueue(redis_url, "run_parse_and_audit", job_id, list(rule_ids)))


def enqueue_audit_only(redis_url: str, job_id: str, rule_ids: List[str]) -> None:
    """兼容旧名：Worker 内拆成各轨审核。"""
    logger.info("入队「仅审核」(兼容入口，将分轨) job_id=%s rules=%d", job_id, len(rule_ids))
    _run_async(_enqueue(redis_url, "run_audit_only", job_id, list(rule_ids)))
