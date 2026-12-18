"""HTTP 客户端重试测试。"""

from unittest.mock import MagicMock, patch

import pytest
import requests

from drawing_review_service.audit.clients import LLMRateLimitExhaustedError, post_chat_completion_with_retry
from drawing_review_service.config.retry import ApiRetryConfig


def test_post_chat_completion_retries_on_429():
    ok = MagicMock()
    ok.status_code = 200
    ok.text = "ok"

    rate_limited = MagicMock()
    rate_limited.status_code = 429
    rate_limited.headers = {}
    rate_limited.text = "Too Many Requests"

    retry = ApiRetryConfig(max_attempts=3, interval_sec=1.0, exponential_backoff=False)
    with patch("audit_model_service.audit.clients.requests.post", side_effect=[rate_limited, ok]) as post:
        with patch("audit_model_service.audit.clients.time.sleep"):
            r = post_chat_completion_with_retry(
                "http://example/v1/chat/completions",
                {"model": "m"},
                {"Authorization": "Bearer x"},
                30,
                retry=retry,
            )
    assert r.status_code == 200
    assert post.call_count == 2


def test_post_chat_completion_exhausted_raises():
    rate_limited = MagicMock()
    rate_limited.status_code = 429
    rate_limited.headers = {}
    rate_limited.text = "Too Many Requests"

    retry = ApiRetryConfig(max_attempts=2, interval_sec=0.1, exponential_backoff=False)
    with patch("audit_model_service.audit.clients.requests.post", return_value=rate_limited):
        with patch("audit_model_service.audit.clients.time.sleep"):
            with pytest.raises(LLMRateLimitExhaustedError) as exc:
                post_chat_completion_with_retry(
                    "http://example/v1/chat/completions",
                    {"model": "m"},
                    {"Authorization": "Bearer x"},
                    30,
                    retry=retry,
                )
    assert "已重试 2 次" in str(exc.value)
