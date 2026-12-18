"""ARQ 入队（须在 async 路由内 await，不可 asyncio.run）。"""

from __future__ import annotations


async def enqueue_text_extract(redis_url: str, task_id: str) -> None:
    from arq import create_pool
    from arq.connections import RedisSettings

    pool = await create_pool(RedisSettings.from_dsn(redis_url))
    try:
        await pool.enqueue_job("run_text_extract", task_id)
    finally:
        await pool.close()


async def enqueue_table_extract(redis_url: str, task_id: str) -> None:
    from arq import create_pool
    from arq.connections import RedisSettings

    pool = await create_pool(RedisSettings.from_dsn(redis_url))
    try:
        await pool.enqueue_job("run_table_extract", task_id)
    finally:
        await pool.close()
