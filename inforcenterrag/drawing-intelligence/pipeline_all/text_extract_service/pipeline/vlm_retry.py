"""为 002 VLM demo 注入 OpenAI 兼容接口的限流重试。

Phase 6+ d：``ApiRetryConfig`` / ``ApiTokenEntry`` 仍从 ``drawing_review_service.config`` 导入；
后续迁入 packages/shared 或 text_extract_service 自有 config 子模块。
"""

from __future__ import annotations

import importlib
import re
import time
from typing import Any, Callable, List, Optional, Tuple

from drawing_review_service.config.retry import ApiRetryConfig
from drawing_review_service.config.token_pool import (
    ApiTokenEntry,
    coalesce_token_entries,
    default_token_base_index,
    pick_token_for_attempt,
)

stdlib_logging = importlib.import_module("logging")
logger = stdlib_logging.getLogger(__name__)

_RETRYABLE_SNIPPETS = (
    "429",
    "too many request",
    "rate limit",
    "502",
    "503",
    "504",
    "限流",
    "请求过于频繁",
)


def _is_retryable_error(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return any(s in msg for s in _RETRYABLE_SNIPPETS)


def _wait_sec(attempt: int, retry: ApiRetryConfig) -> float:
    if retry.exponential_backoff:
        wait = retry.interval_sec * (2**attempt)
    else:
        wait = retry.interval_sec
    return min(wait, retry.max_interval_sec)


def _merge_log_extra(log: Any, api_key_id: str) -> dict[str, Any]:
    base = dict(getattr(log, "extra", {}) or {})
    if api_key_id:
        base["api_key_id"] = api_key_id
    return base


def install_vlm_retry_on_demo(
    vlm_demo: Any,
    *,
    retry: ApiRetryConfig,
    api_tokens: List[str],
    api_token_entries: Optional[List[ApiTokenEntry]] = None,
    log: Optional[Any] = None,
) -> None:
    """替换 vlm_demo 的 OpenAI 流式 VLM 调用，遇 429 等错误按配置重试并轮询 token。"""
    lg = log or logger
    original: Callable[..., Tuple[Any, Any, str]] = vlm_demo._openai_compatible_vision_chat_streaming_json_object
    entries = coalesce_token_entries(api_tokens=api_tokens, api_token_entries=api_token_entries)

    def patched(
        base64_image_uris,
        prompt_text,
        api_base_url,
        model_name,
        api_token,
        status_callback=None,
        max_tokens=8192,
        timing_label="openai_chat",
    ):
        last_err: Optional[BaseException] = None
        last_key_id = "unknown"
        base_idx = default_token_base_index(entries) if entries else 0

        for attempt in range(retry.max_attempts):
            entry = pick_token_for_attempt(
                entries,
                attempt,
                rotate_on_retry=retry.rotate_token_on_retry,
                fallback_token=api_token,
                base_idx=base_idx,
            )
            tok = entry.token or api_token
            last_key_id = entry.token_id or "unknown"
            lg.info(
                "VLM 使用 api_key=%s label=%s（第 %d 次尝试）",
                last_key_id,
                timing_label,
                attempt + 1,
                extra=_merge_log_extra(lg, last_key_id),
            )
            try:
                return original(
                    base64_image_uris,
                    prompt_text,
                    api_base_url,
                    model_name,
                    tok,
                    status_callback=status_callback,
                    max_tokens=max_tokens,
                    timing_label=timing_label,
                )
            except Exception as e:
                last_err = e
                if not _is_retryable_error(e) or attempt >= retry.max_attempts - 1:
                    raise
                wait = _wait_sec(attempt, retry)
                lg.warning(
                    "VLM 限流 api_key=%s label=%s 第 %s/%s 次，%.1fs 后换 key 重试: %s",
                    last_key_id,
                    timing_label,
                    attempt + 2,
                    retry.max_attempts,
                    wait,
                    re.sub(r"\s+", " ", str(e))[:160],
                    extra=_merge_log_extra(lg, last_key_id),
                )
                time.sleep(wait)

        assert last_err is not None
        raise last_err

    vlm_demo._openai_compatible_vision_chat_streaming_json_object = patched
