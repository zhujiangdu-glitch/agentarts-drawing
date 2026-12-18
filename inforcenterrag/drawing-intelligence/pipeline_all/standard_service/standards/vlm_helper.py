"""标准导入用 VLM 多图 JSON 调用（走统一限流重试）。"""

from __future__ import annotations

import importlib
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional

from PIL import Image

from drawing_review_service.audit.clients import parse_json_object, post_chat_completion_with_retry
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

logger = importlib.import_module("logging").getLogger(__name__)


def _encode_image(path: str) -> str:
    import base64
    import math

    # 网关像素预算（hoteamsoft 实测约 8294400）；留余量避免正方形填充后超限
    max_pixels = 8_000_000
    max_side = int(math.sqrt(max_pixels))

    p = Path(path)
    img = Image.open(p).convert("RGB")
    w, h = img.size
    side = max(w, h)
    if side > max_side:
        scale = max_side / float(side)
        nw = max(1, int(round(w * scale)))
        nh = max(1, int(round(h * scale)))
        img = img.resize((nw, nh), Image.Resampling.LANCZOS)
        w, h = img.size
        side = max(w, h)
    if w != h:
        square = Image.new("RGB", (side, side), (255, 255, 255))
        square.paste(img, ((side - w) // 2, (side - h) // 2))
        img = square
    buf = BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
    return f"data:image/png;base64,{b64}"


def vlm_chat_json(
    *,
    api_base_url: str,
    model_name: str,
    api_token: str = "",
    api_tokens: Optional[List[str]] = None,
    api_token_entries: Optional[List[ApiTokenEntry]] = None,
    system_prompt: str,
    user_text: str,
    image_paths: List[str],
    timeout_sec: int = 180,
    retry: Optional[ApiRetryConfig] = None,
    openai_compat: Optional[OpenAICompatOptions] = None,
) -> Dict[str, Any]:
    content: List[Dict[str, Any]] = [{"type": "text", "text": user_text}]
    for path in image_paths:
        if path and Path(path).is_file():
            content.append({"type": "text", "text": f"[参考图] {path}"})
            content.append({"type": "image_url", "image_url": {"url": _encode_image(path)}})

    url = f"{api_base_url.rstrip('/')}/chat/completions"
    entries = coalesce_token_entries(api_tokens=api_tokens, api_token_entries=api_token_entries)
    if not entries and api_token:
        entries = coalesce_token_entries(api_tokens=[api_token])
    cfg = retry or ApiRetryConfig()
    base_idx = default_token_base_index(entries)
    compat = openai_compat or OpenAICompatOptions()

    def _headers_for_attempt(attempt: int) -> Dict[str, str]:
        entry = pick_token_for_attempt(
            entries,
            attempt,
            rotate_on_retry=cfg.rotate_token_on_retry,
            base_idx=base_idx,
        )
        return {
            "Content-Type": "application/json",
            "Authorization": entry.token,
        }

    payload: Dict[str, Any] = {
        "model": model_name,
        "temperature": 0.1,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": content},
        ],
        "max_tokens": 4096,
    }
    apply_openai_compat_fields(payload, compat)

    def _post(body: Dict[str, Any]) -> Dict[str, Any]:
        attempt_ctx: dict[str, str] = {}

        def _log_attempt(attempt: int) -> None:
            tid = token_id_for_attempt(
                entries, attempt, rotate_on_retry=cfg.rotate_token_on_retry, base_idx=base_idx
            )
            attempt_ctx["api_key_id"] = tid
            if tid:
                logger.info("VLM 使用 api_key=%s model=%s（第 %d 次尝试）", tid, model_name, attempt + 1)

        r = post_chat_completion_with_retry(
            url,
            body,
            _headers_for_attempt(0),
            timeout_sec,
            retry=cfg,
            headers_for_attempt=_headers_for_attempt if cfg.rotate_token_on_retry else None,
            on_attempt=_log_attempt,
            attempt_context=attempt_ctx,
        )
        r.raise_for_status()
        text = (r.json().get("choices") or [{}])[0].get("message", {}).get("content") or ""
        return parse_json_object(text)

    try:
        return _post(payload)
    except Exception:
        payload.pop("response_format", None)
        return _post(payload)
