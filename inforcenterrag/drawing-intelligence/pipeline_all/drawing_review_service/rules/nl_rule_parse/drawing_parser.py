# -*- coding: utf-8 -*-
"""绘图区自然语言规则 LLM 结构化解析。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .drawing_prompt import (
    DRAWING_SYSTEM_PROMPT,
    build_drawing_user_prompt,
    extract_drawing_schema_excerpt,
)
from .drawing_validate import validate_and_build_drawing_condition
from .field_library import area_label_zh
from .llm_client import chat_json
from .preflight import run_preflight


def _find_dimension_type(
    dimension_type_id: str,
    dimension_types: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    dim_id = str(dimension_type_id or "").strip()
    if not dim_id:
        return None
    return next((dt for dt in dimension_types if dt.get("id") == dim_id), None)


def _regex_fallback(
    text: str,
    dimension_types: List[Dict[str, Any]],
    operators: List[Dict[str, Any]],
) -> Dict[str, Any]:
    from .parser import _parse_drawing_rule

    result = _parse_drawing_rule(text, dimension_types, operators)
    if result.get("status") != "none":
        result["parse_engine"] = "regex_fallback"
    return result


def parse_drawing_natural_language(
    text: str,
    *,
    dimension_types: List[Dict[str, Any]],
    operators: List[Dict[str, Any]],
    preflight: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    raw = str(text or "").strip()
    if not raw:
        return {"status": "none", "reason": "请输入自然语言规则"}

    if preflight is None:
        preflight = run_preflight(
            raw,
            "drawing_area",
            area_label_zh=area_label_zh("drawing_area"),
            dimension_types=dimension_types,
        )
    if not preflight.get("passed"):
        from .preflight import preflight_failure_response

        return preflight_failure_response(preflight, "drawing_area")

    dim_id = str(preflight.get("dimension_type_id") or "").strip()
    dim_type = _find_dimension_type(dim_id, dimension_types)
    if not dim_type:
        return {
            "status": "none",
            "review_area": "drawing_area",
            "reason": f"未找到尺寸类别 schema：{dim_id}",
        }

    schema_excerpt = extract_drawing_schema_excerpt(
        dim_type,
        operators,
        preflight=preflight,
        text=raw,
    )
    user_prompt = build_drawing_user_prompt(
        text=raw,
        preflight=preflight,
        schema_excerpt=schema_excerpt,
    )

    try:
        llm_raw = chat_json(DRAWING_SYSTEM_PROMPT, user_prompt, label="drawing_parse", source_text=raw)
        result = validate_and_build_drawing_condition(
            llm_raw,
            dim_type=dim_type,
            operators=operators,
            preflight=preflight,
        )
    except (RuntimeError, ValueError, OSError) as e:
        fallback = _regex_fallback(raw, dimension_types, operators)
        if fallback.get("status") != "none":
            fallback["llm_error"] = str(e)
            return fallback
        return {
            "status": "none",
            "review_area": "drawing_area",
            "reason": str(e),
        }

    if result.get("status") == "none":
        fallback = _regex_fallback(raw, dimension_types, operators)
        if fallback.get("status") != "none":
            return fallback

    return result
