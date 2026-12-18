"""识图任务 ARQ 入队（独立队列名）。"""

from __future__ import annotations

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor

logger = logging.getLogger(__name__)
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="recognition-enqueue")


async def _enqueue(redis_url: str, queue_name: str, func_name: str, *args: object) -> None:
    from arq import create_pool
    from arq.connections import RedisSettings

    pool = await create_pool(RedisSettings.from_dsn(redis_url))
    try:
        await pool.enqueue_job(func_name, *args, _queue_name=queue_name)
    finally:
        await pool.close()


def _run_async(coro) -> None:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        asyncio.run(coro)
        return
    fut = _pool.submit(asyncio.run, coro)
    fut.result()


def enqueue_recognition_track(
    redis_url: str,
    queue_name: str,
    recognition_id: str,
    track: str,
) -> None:
    if not redis_url:
        raise RuntimeError("redis_url 未配置")
    q = queue_name or "recognition:queue"
    _run_async(_enqueue(redis_url, q, "run_recognition_track", recognition_id, track))
