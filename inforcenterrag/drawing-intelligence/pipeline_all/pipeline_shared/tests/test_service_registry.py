"""service_registry / redis_config 单测。"""

from __future__ import annotations

from pipeline_shared.redis_config import resolve_queue_redis_url
from pipeline_shared.service_registry import local_http_url, resolve_http_base_url


def test_local_http_url_gateway():
    url = local_http_url("gateway")
    assert url.startswith("http://127.0.0.1:")
    port = int(url.rsplit(":", 1)[-1])
    assert port > 0


def test_resolve_http_base_url_explicit_wins():
    assert (
        resolve_http_base_url(
            service="dimension",
            explicit="http://example.com:9999",
            env_key="DIMENSION_SERVICE_URL",
        )
        == "http://example.com:9999"
    )


def test_resolve_queue_redis_url_from_db():
    url = resolve_queue_redis_url({"queue": {"redis_db": 2}}, default_db=2)
    assert url.startswith("redis://")
    assert url.endswith("/2")
