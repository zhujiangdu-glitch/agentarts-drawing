# -*- coding: utf-8 -*-
"""自然语言规则智能理解：调用 LLM 生成通过/不通过/跳过（不适用）边界样例（不做输入校验）。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .field_library import area_label_zh
from .llm_client import chat_json
from .smart_validate_prompt import (
    SMART_VALIDATE_SYSTEM_PROMPT,
    build_smart_validate_user_prompt,
)

_MAX_EXAMPLES = 4
_MIN_EXAMPLES = 1


def _as_str_list(value: Any) -> List[str]:
    if not isinstance(value, list):
        return []
    out: List[str] = []
    for item in value:
        s = str(item or "").strip()
        if s:
            out.append(s)
    return out


def _normalize_examples(value: Any) -> List[Dict[str, str]]:
    if not isinstance(value, list):
        return []
    out: List[Dict[str, str]] = []
    for item in value:
        if isinstance(item, dict):
            label = str(item.get("label") or "").strip()
            sample = str(item.get("sample") or item.get("text") or item.get("description") or "").strip()
            if not sample:
                continue
            out.append({"label": label or "样例", "sample": sample})
        elif isinstance(item, str) and item.strip():
            out.append({"label": "样例", "sample": item.strip()})
        if len(out) >= _MAX_EXAMPLES:
            break
    return out


def _normalize_result(raw: Dict[str, Any], *, review_area: str, area_label: str) -> Dict[str, Any]:
    thinking = _as_str_list(raw.get("thinking"))
    summary = str(raw.get("summary") or "").strip()
    pass_examples = _normalize_examples(raw.get("pass_examples") or raw.get("passExamples"))
    fail_examples = _normalize_examples(raw.get("fail_examples") or raw.get("failExamples"))
    skip_examples = _normalize_examples(
        raw.get("skip_examples")
        or raw.get("skipExamples")
        or raw.get("na_examples")
        or raw.get("not_applicable_examples")
    )

    if not thinking:
        thinking = [
            f"审查区域：{area_label}",
            "拆分适用前提与通过条件",
            "构造满足约束的通过样例",
            "构造适用范围内违反约束的不通过样例",
            "构造适用前提不满足的跳过/不适用样例",
        ]
    if not summary:
        if pass_examples and fail_examples:
            summary = (
                "已根据规则边界生成通过/不通过/跳过样例，"
                "请确认「不适用」与「不通过」是否区分正确。"
            )
        else:
            summary = "模型未能完整生成边界样例，请检查规则表述后重试。"

    return {
        "review_area": review_area,
        "area_label_zh": area_label,
        # 兼容旧前端字段：本步骤不做校验，恒为可确认
        "is_rule_like": True,
        "area_consistent": True,
        "validation_status": "ok",
        "detected_areas": [],
        "thinking": thinking,
        "pass_examples": pass_examples,
        "fail_examples": fail_examples,
        "skip_examples": skip_examples,
        "suggestions": [],
        "summary": summary,
    }


def smart_validate_natural_language(
    text: str,
    *,
    review_area: str,
    parse_context: Optional[Dict[str, Any]] = None,
    dimension_type_id: Optional[str] = None,
) -> Dict[str, Any]:
    """对自然语言规则做智能理解，返回思考步骤与通过/不通过/跳过样例（不做校验门禁）。"""
    raw_text = str(text or "").strip()
    area = str(review_area or "").strip()
    preferred_dim = str(dimension_type_id or "").strip() or None
    if not raw_text:
        raise ValueError("请输入自然语言规则")
    if not area:
        raise ValueError("请先选择审查图纸区域")
    if area == "drawing_area" and not preferred_dim:
        raise ValueError("请先选择目标类型")

    label = area_label_zh(area)
    user_prompt = build_smart_validate_user_prompt(
        text=raw_text,
        review_area=area,
        area_label_zh=label,
        parse_context=parse_context,
        dimension_type_id=preferred_dim,
    )
    llm_raw = chat_json(
        SMART_VALIDATE_SYSTEM_PROMPT,
        user_prompt,
        label="smart_validate",
        source_text=raw_text,
    )
    result = _normalize_result(llm_raw, review_area=area, area_label=label)

    missing = []
    if len(result["pass_examples"]) < _MIN_EXAMPLES:
        missing.append("通过")
    if len(result["fail_examples"]) < _MIN_EXAMPLES:
        missing.append("不通过")
    if len(result["skip_examples"]) < _MIN_EXAMPLES:
        missing.append("跳过")
    if missing:
        result["summary"] = (
            (result["summary"] + " " if result["summary"] else "")
            + f"（提示：{'/'.join(missing)}样例不足，可改写规则表述后再次理解）"
        ).strip()

    return result
