"""Redis 连接：shared.yaml 提供 host/port，各服务 queue.redis_db 指定 DB。"""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Any, Mapping, Sequence
from urllib.parse import urlparse

from pipeline_shared.service_registry import pipeline_all_root


@lru_cache(maxsize=1)
def load_shared_config() -> dict[str, Any]:
    from drawing_review_service.config.yaml_loader import load_yaml_with_includes

    path = pipeline_all_root() / "config" / "shared.yaml"
    data = load_yaml_with_includes(path)
    return data if isinstance(data, dict) else {}


def redis_endpoint(data: Mapping[str, Any] | None = None) -> tuple[str, int]:
    merged: dict[str, Any] = dict(load_shared_config())
    if data:
        block = data.get("redis")
        if isinstance(block, dict) and block:
            merged["redis"] = {**(merged.get("redis") or {}), **block}
    redis_block = merged.get("redis") or {}
    host = str(redis_block.get("host") or "127.0.0.1").strip() or "127.0.0.1"
    port = int(redis_block.get("port") or 6379)
    return host, max(1, min(port, 65535))


def resolve_queue_redis_url(
    data: Mapping[str, Any] | None,
    *,
    env_keys: Sequence[str] = ("REDIS_URL",),
    default_db: int | None = None,
) -> str:
    """完整 redis_url 或 env 优先；否则 redis://{shared.host}:{shared.port}/{queue.redis_db}。"""
    for key in env_keys:
        val = os.environ.get(key, "").strip()
        if val:
            return val

    queue = dict((data or {}).get("queue") or {})
    explicit = str(queue.get("redis_url") or "").strip()
    if explicit:
        return explicit

    db_raw = queue.get("redis_db")
    if db_raw is None and default_db is not None:
        db_raw = default_db
    if db_raw is None:
        shared_queue = load_shared_config().get("queue") or {}
        db_raw = shared_queue.get("redis_db")
        if db_raw is None:
            shared_url = str(shared_queue.get("redis_url") or "").strip()
            if shared_url:
                return shared_url

    if db_raw is None:
        return ""

    host, port = redis_endpoint(data if isinstance(data, dict) else None)
    return f"redis://{host}:{port}/{int(db_raw)}"


def parse_redis_probe_target(redis_url: str) -> tuple[str, int]:
    """从 redis_url 提取 TCP 探测用的 host/port。"""
    raw = str(redis_url or "").strip()
    if not raw:
        host, port = redis_endpoint()
        return host, port
    parsed = urlparse(raw)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 6379
    return host, port


def clear_cache() -> None:
    load_shared_config.cache_clear()
