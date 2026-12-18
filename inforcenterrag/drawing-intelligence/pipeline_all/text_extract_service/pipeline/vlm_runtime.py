"""统一从 text-extract 配置解析 VLM 端点（PDF / DWG / PRT 共用）。"""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Tuple


@lru_cache(maxsize=1)
def _cached_endpoint() -> Tuple[str, str, str, int]:
    from text_extract_service.config.loader import load_config

    cfg = load_config()
    base = str(cfg.vlm_api_base_url or "").rstrip("/")
    model = str(cfg.vlm_model_name or "").strip()
    token = str(cfg.pick_vlm_token() or "").strip()
    if token and not token.lower().startswith("bearer "):
        token = f"Bearer {token}"
    timeout = int(getattr(cfg, "vlm_timeout_sec", 300) or 300)
    return base, model, token, timeout


def get_vlm_endpoint(*, refresh: bool = False) -> Tuple[str, str, str]:
    """返回 (api_base, model_name, Authorization token)。"""
    if refresh:
        _cached_endpoint.cache_clear()
    # 允许进程内环境变量临时覆盖（调试）
    base = (os.environ.get("VLM_API_BASE_URL") or "").rstrip("/")
    model = (os.environ.get("VLM_MODEL_NAME") or "").strip()
    raw = (
        os.environ.get("VLM_API_TOKEN")
        or os.environ.get("VLM_API_KEY")
        or ""
    ).strip()
    if base and model and raw:
        token = raw if raw.lower().startswith("bearer ") else f"Bearer {raw}"
        return base, model, token
    cfg_base, cfg_model, cfg_token, _ = _cached_endpoint()
    return (
        base or cfg_base,
        model or cfg_model,
        (raw if raw.lower().startswith("bearer ") else f"Bearer {raw}") if raw else cfg_token,
    )


def vlm_http_headers(token: str) -> dict:
    """OpenAI 兼容请求头。访问方式由 VLM_ACCESS、VLM_API_KEY_HEADER 决定。"""
    from pipeline_shared.openai_provider import authorization_headers

    headers = {"Content-Type": "application/json"}
    headers.update(
        authorization_headers(
            token,
            os.getenv("VLM_ACCESS", "direct"),
            os.getenv("VLM_API_KEY_HEADER", "Authorization"),
        )
    )
    return headers


def get_vlm_timeout_sec() -> int:
    env = os.environ.get("PRT_VLM_TIMEOUT") or os.environ.get("DWG_VLM_TIMEOUT") or ""
    if env.strip().isdigit():
        return int(env.strip())
    return _cached_endpoint()[3]
