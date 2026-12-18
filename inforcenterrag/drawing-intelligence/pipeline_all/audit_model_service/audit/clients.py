"""JSON 解析与 LLM/VLM HTTP 客户端（含可配置限流重试）。"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

from drawing_review_service.config.openai_endpoint import (
    OpenAICompatOptions,
    apply_openai_compat_fields,
)
from drawing_review_service.config.retry import ApiRetryConfig
from drawing_review_service.config.token_pool import (
    ApiTokenEntry,
    coalesce_token_entries,
    default_token_base_index,
    pick_token_for_attempt,
    token_id_for_attempt,
)

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS = frozenset({429, 502, 503, 504})
_RATE_LIMIT_BODY_PATTERNS = (
    "rate limit",
    "too many request",
    "too many requests",
    "限流",
    "次数过多",
    "请求过于频繁",
    "quota",
)


class LLMRateLimitExhaustedError(requests.HTTPError):
    """重试耗尽仍被限流。"""

    def __init__(self, message: str, *, last_response: Optional[requests.Response] = None) -> None:
        super().__init__(message)
        self.last_response = last_response


def strip_markdown_fence(text: str) -> str:
    t = (text or "").strip()
    if not t.startswith("```"):
        return t
    lines = t.split("\n")
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    while lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines).strip()


def parse_json_object(text: str) -> Dict[str, Any]:
    s = strip_markdown_fence(text or "")
    if not s:
        raise ValueError("模型输出为空")
    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    dec = json.JSONDecoder()
    pos = 0
    while pos < len(s):
        i = s.find("{", pos)
        if i < 0:
            break
        try:
            obj, end = dec.raw_decode(s, i)
        except json.JSONDecodeError:
            pos = i + 1
            continue
        if isinstance(obj, dict):
            return obj
        pos = end if end > pos else i + 1
    raise ValueError(f"未找到合法 JSON 对象: {(text or '')[:200]}")


def clip_audit_text(text: str, max_chars: int) -> str:
    """截断审核说明：max_chars<=0 不截；超出则保留 max_chars-1 字再加省略号。"""
    text = str(text or "").strip()
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    if max_chars == 1:
        return "…"
    return text[: max_chars - 1].rstrip() + "…"


def clip_audit_result(result: Any, max_chars: int) -> Any:
    """截断 AuditResult 上的 summary / issue.reason / item_details.reason。"""
    if result is None or max_chars <= 0:
        return result
    summary = getattr(result, "audit_summary", None)
    if summary is not None:
        result.audit_summary = clip_audit_text(str(summary), max_chars)
    for issue in getattr(result, "issue_list", None) or []:
        reason = getattr(issue, "reason", None)
        if reason is not None:
            issue.reason = clip_audit_text(str(reason), max_chars)
    items = getattr(result, "item_details", None) or []
    clipped_items = []
    for item in items:
        if isinstance(item, dict):
            row = dict(item)
            if "reason" in row:
                row["reason"] = clip_audit_text(str(row.get("reason") or ""), max_chars)
            clipped_items.append(row)
        else:
            clipped_items.append(item)
    if clipped_items:
        result.item_details = clipped_items
    return result


def normalize_item_results(raw: Dict[str, Any]) -> List[Dict[str, str]]:
    items = raw.get("item_results") or raw.get("annotation_results") or []
    rows: List[Dict[str, str]] = []
    if not isinstance(items, list):
        return rows
    for item in items:
        if not isinstance(item, dict):
            continue
        ann_id = str(item.get("annotation_id") or "")
        status = str(item.get("status") or item.get("audit_status") or "").upper()
        if status not in ("PASS", "FAIL"):
            status = "FAIL"
        reason = str(item.get("reason") or item.get("summary") or "")
        rows.append(
            {
                "annotation_id": ann_id,
                "field_name": "",
                "item_status": status,
                "reason": reason,
            }
        )
    return rows


def normalize_audit_result(raw: Dict[str, Any]) -> Tuple[str, List[Dict[str, str]], str, List[Dict[str, str]]]:
    status = str(raw.get("audit_status") or "FAIL").upper()
    if status not in ("PASS", "FAIL"):
        status = "FAIL"
    issues_raw = raw.get("issue_list") or []
    issues: List[Dict[str, str]] = []
    if isinstance(issues_raw, list):
        for item in issues_raw:
            if not isinstance(item, dict):
                continue
            issues.append(
                {
                    "field_name": str(item.get("field_name") or ""),
                    "annotation_id": str(item.get("annotation_id") or ""),
                    "crop_path": str(item.get("crop_path") or ""),
                    "reason": str(item.get("reason") or ""),
                }
            )
    summary = str(raw.get("audit_summary") or raw.get("summary") or "").strip()
    item_results = normalize_item_results(raw)
    return status, issues, summary, item_results


def _response_indicates_rate_limit(response: requests.Response) -> bool:
    if response.status_code in _RETRYABLE_STATUS:
        return True
    if response.status_code >= 400:
        body = (response.text or "").lower()
        return any(p in body for p in _RATE_LIMIT_BODY_PATTERNS)
    return False


def _compute_wait_sec(
    response: requests.Response,
    attempt: int,
    retry: ApiRetryConfig,
) -> float:
    if retry.exponential_backoff:
        wait = retry.interval_sec * (2**attempt)
    else:
        wait = retry.interval_sec
    retry_after = response.headers.get("Retry-After")
    if retry_after:
        try:
            wait = max(wait, float(retry_after))
        except ValueError:
            pass
    return min(wait, retry.max_interval_sec)


def post_chat_completion_with_retry(
    url: str,
    payload: Dict[str, Any],
    headers: Dict[str, str],
    timeout_sec: int,
    *,
    retry: Optional[ApiRetryConfig] = None,
    headers_for_attempt: Optional[Callable[[int], Dict[str, str]]] = None,
    on_attempt: Optional[Callable[[int], None]] = None,
    attempt_context: Optional[dict[str, str]] = None,
) -> requests.Response:
    """POST chat/completions；遇 429/限流文案则按配置间隔重试。"""
    cfg = retry or ApiRetryConfig()
    last_response: Optional[requests.Response] = None

    for attempt in range(cfg.max_attempts):
        if on_attempt:
            on_attempt(attempt)
        req_headers = headers_for_attempt(attempt) if headers_for_attempt else headers
        r = requests.post(url, json=payload, headers=req_headers, timeout=timeout_sec)
        last_response = r

        if not _response_indicates_rate_limit(r):
            return r

        if attempt >= cfg.max_attempts - 1:
            snippet = re.sub(r"\s+", " ", (r.text or "")[:300])
            raise LLMRateLimitExhaustedError(
                f"LLM/VLM 调用限流，已重试 {cfg.max_attempts} 次仍失败（HTTP {r.status_code}）: {snippet}",
                last_response=r,
            )

        wait = _compute_wait_sec(r, attempt, cfg)
        key_id = (attempt_context or {}).get("api_key_id") or "?"
        logger.warning(
            "LLM/VLM 限流 HTTP %s api_key=%s，%.1fs 后第 %s/%s 次重试: %s",
            r.status_code,
            key_id,
            wait,
            attempt + 2,
            cfg.max_attempts,
            (r.text or "")[:120],
        )
        time.sleep(wait)

    assert last_response is not None
    return last_response



class LlmClient:
    def __init__(
        self,
        api_base_url: str,
        model_name: str,
        api_token: str = "",
        timeout_sec: int = 120,
        *,
        api_tokens: Optional[List[str]] = None,
        api_token_entries: Optional[List[ApiTokenEntry]] = None,
        retry: Optional[ApiRetryConfig] = None,
        openai_compat: Optional[OpenAICompatOptions] = None,
        provider: str = "",
    ) -> None:
        self.api_base_url = api_base_url.rstrip("/")
        self.model_name = model_name
        self.timeout_sec = timeout_sec
        self.retry = retry or ApiRetryConfig()
        self.openai_compat = openai_compat or OpenAICompatOptions()
        self.provider = (provider or "").strip()
        self.api_token_entries = coalesce_token_entries(
            api_tokens=api_tokens,
            api_token_entries=api_token_entries,
        )
        if not self.api_token_entries and api_token:
            self.api_token_entries = coalesce_token_entries(api_tokens=[api_token])

    def _headers_for_attempt(self, attempt: int, *, base_idx: int | None = None) -> Dict[str, str]:
        entry = pick_token_for_attempt(
            self.api_token_entries,
            attempt,
            rotate_on_retry=self.retry.rotate_token_on_retry,
            base_idx=base_idx,
        )
        return {
            "Content-Type": "application/json",
            "Authorization": entry.token,
        }

    def chat_json(self, system_prompt: str, user_prompt: str) -> Dict[str, Any]:
        url = f"{self.api_base_url}/chat/completions"
        payload: Dict[str, Any] = {
            "model": self.model_name,
            "temperature": 0.1,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "max_tokens": 4096,
        }
        apply_openai_compat_fields(payload, self.openai_compat)

        def _call(body: Dict[str, Any]) -> Dict[str, Any]:
            attempt_ctx: dict[str, str] = {}
            base_idx = default_token_base_index(self.api_token_entries)

            def _headers_for_attempt(attempt: int) -> Dict[str, str]:
                return self._headers_for_attempt(attempt, base_idx=base_idx)

            def _log_attempt(attempt: int) -> None:
                tid = token_id_for_attempt(
                    self.api_token_entries,
                    attempt,
                    rotate_on_retry=self.retry.rotate_token_on_retry,
                    base_idx=base_idx,
                )
                attempt_ctx["api_key_id"] = tid
                if tid:
                    logger.info(
                        "LLM 使用 api_key=%s model=%s provider=%s（第 %d 次尝试）",
                        tid,
                        self.model_name,
                        self.provider or "-",
                        attempt + 1,
                    )

            r = post_chat_completion_with_retry(
                url,
                body,
                _headers_for_attempt(0),
                self.timeout_sec,
                retry=self.retry,
                headers_for_attempt=_headers_for_attempt if self.retry.rotate_token_on_retry else None,
                on_attempt=_log_attempt,
                attempt_context=attempt_ctx,
            )
            r.raise_for_status()
            content = (r.json().get("choices") or [{}])[0].get("message", {}).get("content") or ""
            return parse_json_object(content)

        try:
            return _call(payload)
        except requests.HTTPError:
            payload.pop("response_format", None)
            return _call(payload)


class VlmClient:
    def __init__(
        self,
        api_base_url: str,
        model_name: str,
        api_token: str = "",
        timeout_sec: int = 120,
        *,
        api_tokens: Optional[List[str]] = None,
        api_token_entries: Optional[List[ApiTokenEntry]] = None,
        retry: Optional[ApiRetryConfig] = None,
        openai_compat: Optional[OpenAICompatOptions] = None,
        provider: str = "",
    ) -> None:
        self.api_base_url = api_base_url.rstrip("/")
        self.model_name = model_name
        self.timeout_sec = timeout_sec
        self.retry = retry or ApiRetryConfig()
        self.openai_compat = openai_compat or OpenAICompatOptions()
        self.provider = (provider or "").strip()
        self.api_token_entries = coalesce_token_entries(
            api_tokens=api_tokens,
            api_token_entries=api_token_entries,
        )
        if not self.api_token_entries and api_token:
            self.api_token_entries = coalesce_token_entries(api_tokens=[api_token])

    def _headers_for_attempt(self, attempt: int, *, base_idx: int | None = None) -> Dict[str, str]:
        entry = pick_token_for_attempt(
            self.api_token_entries,
            attempt,
            rotate_on_retry=self.retry.rotate_token_on_retry,
            base_idx=base_idx,
        )
        return {
            "Content-Type": "application/json",
            "Authorization": entry.token,
        }

    def _encode_image(self, path: str) -> str:
        import base64
        import math
        from io import BytesIO
        from pathlib import Path

        from PIL import Image

        max_side = int(math.sqrt(8_000_000))
        p = Path(path)
        img = Image.open(p).convert("RGB")
        w, h = img.size
        side = max(w, h)
        if side > max_side:
            scale = max_side / float(side)
            w = max(1, int(round(w * scale)))
            h = max(1, int(round(h * scale)))
            img = img.resize((w, h), Image.Resampling.LANCZOS)
            side = max(w, h)
        if w != h:
            square = Image.new("RGB", (side, side), (255, 255, 255))
            square.paste(img, ((side - w) // 2, (side - h) // 2))
            img = square
        buf = BytesIO()
        img.save(buf, format="PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
        return f"data:image/png;base64,{b64}"

    def audit_batch(
        self,
        system_prompt: str,
        user_text: str,
        image_paths: List[str],
        few_shot: Optional[List[Tuple[str, str]]] = None,
    ) -> Dict[str, Any]:
        content: List[Dict[str, Any]] = [{"type": "text", "text": user_text}]
        for path, desc in few_shot or []:
            content.append({"type": "text", "text": f"[示例图说明] {desc}"})
            content.append({"type": "image_url", "image_url": {"url": self._encode_image(path)}})
        for path in image_paths:
            content.append({"type": "text", "text": f"[待审切图] {path}"})
            content.append({"type": "image_url", "image_url": {"url": self._encode_image(path)}})

        url = f"{self.api_base_url}/chat/completions"
        payload: Dict[str, Any] = {
            "model": self.model_name,
            "temperature": 0.1,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": content},
            ],
            "max_tokens": 4096,
        }
        apply_openai_compat_fields(payload, self.openai_compat)

        def _call(body: Dict[str, Any]) -> Dict[str, Any]:
            attempt_ctx: dict[str, str] = {}
            base_idx = default_token_base_index(self.api_token_entries)

            def _headers_for_attempt(attempt: int) -> Dict[str, str]:
                return self._headers_for_attempt(attempt, base_idx=base_idx)

            def _log_attempt(attempt: int) -> None:
                tid = token_id_for_attempt(
                    self.api_token_entries,
                    attempt,
                    rotate_on_retry=self.retry.rotate_token_on_retry,
                    base_idx=base_idx,
                )
                attempt_ctx["api_key_id"] = tid
                if tid:
                    logger.info(
                        "VLM 使用 api_key=%s model=%s provider=%s（第 %d 次尝试）",
                        tid,
                        self.model_name,
                        self.provider or "-",
                        attempt + 1,
                    )

            r = post_chat_completion_with_retry(
                url,
                body,
                _headers_for_attempt(0),
                self.timeout_sec,
                retry=self.retry,
                headers_for_attempt=_headers_for_attempt if self.retry.rotate_token_on_retry else None,
                on_attempt=_log_attempt,
                attempt_context=attempt_ctx,
            )
            r.raise_for_status()
            text = (r.json().get("choices") or [{}])[0].get("message", {}).get("content") or ""
            return parse_json_object(text)

        try:
            return _call(payload)
        except requests.HTTPError:
            payload.pop("response_format", None)
            return _call(payload)
