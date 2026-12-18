# -*- coding: utf-8 -*-
"""文本区自然语言规则 LLM 解析。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .field_library import area_label_zh, fetch_template_fields
from .llm_client import chat_json
from .preflight import preflight_failure_response, run_preflight
from .text_prompt import TEXT_SYSTEM_PROMPT, build_text_user_prompt, extract_text_schema_excerpt
from .text_validate import validate_and_build_text_condition


def parse_text_natural_language(
    text: str,
    *,
    review_area: str,
    text_schema_doc: Dict[str, Any],
    template_config_url: str,
    preflight: Optional[Dict[str, Any]] = None,
    text_audit_grain: str = "area",
    text_audit_property: str = "",
) -> Dict[str, Any]:
    raw = str(text or "").strip()
    if not raw:
        return {"status": "none", "reason": "请输入自然语言规则"}

    grain = str(text_audit_grain or "area")
    prop = str(text_audit_property or "")
    if isinstance(preflight, dict) and preflight:
        pf = dict(preflight)
        grain = str(pf.get("text_audit_grain") or grain)
        prop = str(pf.get("text_audit_property") or prop)
    else:
        pf = run_preflight(
            raw,
            review_area,
            area_label_zh=area_label_zh(review_area),
            text_audit_grain=grain,
            text_audit_property=prop,
        )
    if not pf.get("passed"):
        return preflight_failure_response(pf, review_area)

    rule_editor = (text_schema_doc or {}).get("rule_editor") or {}
    schema_excerpt = extract_text_schema_excerpt(rule_editor)

    try:
        field_names = fetch_template_fields(template_config_url, review_area)
    except RuntimeError as e:
        return {
            "status": "none",
            "review_area": review_area,
            "reason": str(e),
        }

    user_prompt = build_text_user_prompt(
        text=raw,
        review_area=review_area,
        area_label_zh=area_label_zh(review_area),
        field_names=field_names,
        schema_excerpt=schema_excerpt,
        text_audit_grain=grain,
        text_audit_property=prop,
    )

    llm_raw = chat_json(TEXT_SYSTEM_PROMPT, user_prompt, label="text_parse", source_text=raw)
    result = validate_and_build_text_condition(
        llm_raw,
        review_area=review_area,
        field_names=field_names,
        schema_excerpt=schema_excerpt,
        text_audit_grain=grain,
        text_audit_property=prop,
    )
    result["preflight"] = pf
    return result
