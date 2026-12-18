"""ARQ 入队。"""

from __future__ import annotations


async def enqueue_dimension_extract(redis_url: str, task_id: str) -> None:
    from arq import create_pool
    from arq.connections import RedisSettings

    pool = await create_pool(RedisSettings.from_dsn(redis_url))
    try:
        await pool.enqueue_job("run_dimension_extract", task_id)
    finally:
        await pool.close()
