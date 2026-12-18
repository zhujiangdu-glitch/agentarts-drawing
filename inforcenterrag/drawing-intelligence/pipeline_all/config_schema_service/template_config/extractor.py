"""VLM 轻量字段名抽取。"""

from __future__ import annotations

import logging
from typing import List, Optional

from drawing_review_service.config.openai_endpoint import OpenAICompatOptions
from drawing_review_service.config.retry import ApiRetryConfig
from standard_service.standards.vlm_helper import vlm_chat_json
from config_schema_service.template_config.models import EXTRACT_MODULES, FIELD_AREAS
from config_schema_service.template_config.prompts import PROMPT_BUILDERS

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "你是工程图纸分析助手。严格按用户要求输出 JSON，不要输出其它文字。"
    "只输出图中实际可见的字段名/列名；无对应区域则必须返回空数组。"
    "禁止凭经验、惯例或行业标准编造字段。"
)


def normalize_field_names(raw: object) -> List[str]:
    if not isinstance(raw, list):
        return []
    out: List[str] = []
    seen = set()
    for item in raw:
        name = str(item or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        out.append(name)
    return out


def merge_field_lists(*lists: List[str]) -> List[str]:
    seen = set()
    out: List[str] = []
    for lst in lists:
        for name in lst:
            s = (name or "").strip()
            if not s or s in seen:
                continue
            seen.add(s)
            out.append(s)
    return out


def extract_module_fields(
    image_path: str,
    module: str,
    *,
    api_base_url: str,
    model_name: str,
    api_token: str = "",
    api_tokens: Optional[List[str]] = None,
    timeout_sec: int = 180,
    retry: Optional[ApiRetryConfig] = None,
    openai_compat: Optional[OpenAICompatOptions] = None,
) -> List[str]:
    if module not in EXTRACT_MODULES:
        raise ValueError(f"未知模块: {module}")
    builder = PROMPT_BUILDERS[module]
    user_text = builder()
    result = vlm_chat_json(
        api_base_url=api_base_url,
        model_name=model_name,
        api_token=api_token,
        api_tokens=api_tokens,
        system_prompt=SYSTEM_PROMPT,
        user_text=user_text,
        image_paths=[image_path],
        timeout_sec=timeout_sec,
        retry=retry,
        openai_compat=openai_compat,
    )
    if module == "title_block" or module == "additional_block":
        fields = normalize_field_names(result.get("fields"))
    else:
        fields = normalize_field_names(result.get("columns"))
    logger.info("模板字段抽取 %s: %d 项 (%s)", module, len(fields), image_path)
    return fields


def parse_fields_from_vlm_result(module: str, result: dict) -> List[str]:
    if module in ("title_block", "additional_block"):
        return normalize_field_names(result.get("fields"))
    return normalize_field_names(result.get("columns"))


def validate_area(area: str) -> str:
    if area not in FIELD_AREAS:
        raise ValueError(f"无效区域: {area}，可选: {', '.join(FIELD_AREAS)}")
    return area
