"""VLM 限流重试单元测试。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from drawing_review_service.config.retry import ApiRetryConfig
from drawing_review_service.config.token_pool import ApiTokenEntry
from text_extract_service.pipeline.vlm_retry import install_vlm_retry_on_demo


def test_vlm_retry_recovers_after_429() -> None:
    calls: list[str] = []

    def original(*args, **kwargs):
        tok = kwargs.get("api_token") or (args[4] if len(args) > 4 else "")
        calls.append(str(tok))
        if len(calls) < 2:
            raise ValueError("429 Client Error: Too Many Requests")
        return {"ok": True}, {}, "{}"

    demo = SimpleNamespace(_openai_compatible_vision_chat_streaming_json_object=original)
    retry = ApiRetryConfig(max_attempts=3, interval_sec=0.01, exponential_backoff=False, rotate_token_on_retry=True)
    install_vlm_retry_on_demo(
        demo,
        retry=retry,
        api_tokens=["Bearer a", "Bearer b"],
        api_token_entries=[
            ApiTokenEntry(token_id="key-a", token="Bearer a"),
            ApiTokenEntry(token_id="key-b", token="Bearer b"),
        ],
    )

    parsed, _, raw = demo._openai_compatible_vision_chat_streaming_json_object(
        ["img"],
        "prompt",
        "http://x/v1",
        "model",
        "Bearer a",
    )
    assert parsed == {"ok": True}
    assert len(calls) == 2
    assert raw == "{}"


def test_vlm_retry_logs_api_key_on_rate_limit(caplog) -> None:
    import importlib
    import logging

    caplog.set_level(logging.INFO)

    def original(*args, **kwargs):
        raise ValueError("429 Client Error: Too Many Requests")

    from drawing_review_service.config.token_pool import ApiTokenEntry

    demo = SimpleNamespace(_openai_compatible_vision_chat_streaming_json_object=original)
    retry = ApiRetryConfig(max_attempts=2, interval_sec=0.01, exponential_backoff=False)
    install_vlm_retry_on_demo(
        demo,
        retry=retry,
        api_tokens=["Bearer a"],
        api_token_entries=[ApiTokenEntry(token_id="key-a", token="Bearer a")],
    )

    with pytest.raises(ValueError):
        demo._openai_compatible_vision_chat_streaming_json_object(
            [], "p", "http://x/v1", "m", "Bearer a", timing_label="vlm_test"
        )

    combined = caplog.text
    assert "api_key=key-a" in combined
    assert "VLM 限流 api_key=key-a" in combined


def test_vlm_retry_non_retryable_raises_immediately() -> None:
    def original(*args, **kwargs):
        raise ValueError("invalid json from model")

    demo = SimpleNamespace(_openai_compatible_vision_chat_streaming_json_object=original)
    install_vlm_retry_on_demo(
        demo,
        retry=ApiRetryConfig(max_attempts=3, interval_sec=0.01),
        api_tokens=["Bearer x"],
    )
    with pytest.raises(ValueError, match="invalid json"):
        demo._openai_compatible_vision_chat_streaming_json_object(
            [], "p", "http://x/v1", "m", "Bearer x"
        )
