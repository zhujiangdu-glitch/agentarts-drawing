"""OpenAI 兼容端点解析（LLM/VLM 共用契约）。

各服务 YAML 的 ``llm:`` / ``vlm:`` 经本模块解析后得到统一字段；
环境变量可覆盖 YAML，便于 Compose / 本机切换提供商而不改仓库默认值。

契约：
- ``api_base_url``：须指向含 ``/v1`` 或 ``/v2`` 的根；没有版本后缀时补 ``/v1``
- 调用路径：``{api_base_url}/chat/completions``
- Token：``Authorization: Bearer …``（缺前缀时自动补）
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional


DEFAULT_API_BASE = "http://ai.hoteamsoft.com:8801/v1"
DEFAULT_MODEL = "Qwen3.6-35B-A3B"


@dataclass(frozen=True)
class OpenAICompatOptions:
    """请求体厂商扩展开关（公有云通常关掉 thinking 类字段）。"""

    request_json_object: bool = True
    send_thinking_flags: bool = False


@dataclass(frozen=True)
class ResolvedOpenAIEndpoint:
    provider: str
    api_base_url: str
    model_name: str
    timeout_sec: int
    openai_compat: OpenAICompatOptions


def _env(*keys: str) -> str:
    for k in keys:
        v = (os.environ.get(k) or "").strip()
        if v:
            return v
    return ""


def _compat_from_block(block: Mapping[str, Any], *, default_thinking: bool) -> OpenAICompatOptions:
    raw = block.get("openai_compat")
    if not isinstance(raw, dict):
        raw = {}
    return OpenAICompatOptions(
        request_json_object=bool(raw.get("request_json_object", True)),
        send_thinking_flags=bool(
            raw.get(
                "send_thinking_flags",
                block.get("send_thinking_flags", default_thinking),
            )
        ),
    )


def normalize_openai_base_url(url: str) -> str:
    """规范化 OpenAI 兼容根路径。已以 /v1 或 /v2 结尾则保持，否则补 /v1。"""
    base = (url or "").strip().rstrip("/")
    if not base:
        return DEFAULT_API_BASE
    if base.endswith(("/v1", "/v2")):
        return base
    return f"{base}/v1"


def resolve_openai_endpoint(
    block: Optional[Mapping[str, Any]],
    *,
    role: str,
    fallback: Optional[Mapping[str, Any]] = None,
    default_base: str = DEFAULT_API_BASE,
    default_model: str = DEFAULT_MODEL,
    default_timeout: int = 120,
    default_send_thinking: bool = False,
) -> ResolvedOpenAIEndpoint:
    """从 ``llm``/``vlm`` 块 + 环境变量解析端点。

    ``role`` 为 ``llm`` 或 ``vlm``，决定环境变量前缀。
    """
    primary = dict(block or {})
    fb = dict(fallback or {})
    role_u = role.upper()

    base = _env(f"{role_u}_API_BASE_URL", f"{role_u}_BASE_URL")
    if not base and role == "vlm":
        base = _env("LLM_API_BASE_URL", "LLM_BASE_URL")
    if not base:
        base = str(primary.get("api_base_url") or fb.get("api_base_url") or default_base)

    model = _env(f"{role_u}_MODEL_NAME", f"{role_u}_MODEL")
    if not model and role == "vlm":
        model = _env("LLM_MODEL_NAME", "LLM_MODEL")
    if not model:
        model = str(primary.get("model_name") or fb.get("model_name") or default_model)

    provider = _env(f"{role_u}_PROVIDER") or str(
        primary.get("provider") or fb.get("provider") or "custom"
    )

    timeout_raw = _env(f"{role_u}_TIMEOUT_SEC")
    if timeout_raw.isdigit():
        timeout_sec = int(timeout_raw)
    else:
        timeout_sec = int(primary.get("timeout_sec") or fb.get("timeout_sec") or default_timeout)

    compat_src = primary if primary.get("openai_compat") is not None or "send_thinking_flags" in primary else fb
    if not compat_src:
        compat_src = primary
    openai_compat = _compat_from_block(compat_src or primary, default_thinking=default_send_thinking)

    return ResolvedOpenAIEndpoint(
        provider=provider.strip() or "custom",
        api_base_url=normalize_openai_base_url(base),
        model_name=model.strip() or default_model,
        timeout_sec=max(30, timeout_sec),
        openai_compat=openai_compat,
    )


def apply_openai_compat_fields(payload: Dict[str, Any], opts: OpenAICompatOptions) -> Dict[str, Any]:
    """按开关写入/剥离扩展字段（原地修改并返回）。"""
    if opts.request_json_object:
        payload.setdefault("response_format", {"type": "json_object"})
    else:
        payload.pop("response_format", None)
    if opts.send_thinking_flags:
        payload["chat_template_kwargs"] = {"enable_thinking": False}
        payload["enable_thinking"] = False
    else:
        payload.pop("chat_template_kwargs", None)
        payload.pop("enable_thinking", None)
    return payload
