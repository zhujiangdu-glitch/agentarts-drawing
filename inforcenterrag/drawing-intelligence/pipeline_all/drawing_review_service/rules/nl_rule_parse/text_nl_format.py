# -*- coding: utf-8 -*-
"""文本区自然语言规则 → 结构化条件的自然语言展示。"""

from __future__ import annotations

from typing import Any, Dict, List

AREA_ASSERTION_LABEL = "必须包含"
FIELD_ASSERTION_LABEL = "必须填写"
# 兼容旧常量名
ASSERTION_LABEL = FIELD_ASSERTION_LABEL
SEGMENT_ATTRIBUTE = "segment_left_to_right"

AREA_EXISTENCE_TARGETS = frozenset({"first_page_table", "every_page_table"})


def _area_label(review_area: str) -> str:
    return {
        "title_block": "标题栏",
        "bom": "明细栏",
        "revisions": "变更栏",
    }.get(review_area, review_area)


def _op_label(condition: Dict[str, Any], operators: List[Dict[str, Any]]) -> str:
    op = condition.get("operator") or {}
    if isinstance(op, dict) and op.get("label_zh"):
        return str(op["label_zh"])
    op_id = op if isinstance(op, str) else op.get("id")
    for item in operators:
        if item.get("id") == op_id:
            return str(item.get("label_zh") or op_id)
    return str(op_id or "")


def _resolve_existence_label(review_area: str, condition: Dict[str, Any]) -> str:
    label = condition.get("target_label") or ""
    if label:
        return str(label)
    area = _area_label(review_area)
    target = str(condition.get("existence_target") or "")
    prop = str(condition.get("property") or "")
    if target == "first_page_table":
        return f"首页 - {area}"
    if target == "every_page_table":
        return f"每页 - {area}"
    if target == "field_required" and prop:
        return f"{area} - {prop}"
    return target


def format_text_condition_nl(
    review_area: str,
    condition: Dict[str, Any],
    *,
    content_operators: List[Dict[str, Any]] | None = None,
) -> str:
    kind = str(condition.get("condition_kind") or condition.get("rule_category_group") or "")
    area = _area_label(review_area)
    target = str(condition.get("existence_target") or "")

    if kind in ("area_existence", "field_required", "existence"):
        if kind == "area_existence" or target in AREA_EXISTENCE_TARGETS:
            scope = "首页" if target == "first_page_table" else "每页" if target == "every_page_table" else ""
            assertion = str((condition.get("operator") or {}).get("label_zh") or "").strip()
            if not assertion or assertion == AREA_ASSERTION_LABEL:
                assertion = f"{AREA_ASSERTION_LABEL}{area}"
            return f"{scope}{assertion}" if scope else assertion
        label = _resolve_existence_label(review_area, condition)
        assertion = (
            str((condition.get("operator") or {}).get("label_zh") or "")
            or FIELD_ASSERTION_LABEL
        )
        return f"{label}{assertion}"

    if kind == "content":
        prop = condition.get("property") or ""
        op_label = _op_label(condition, content_operators or [])
        val = condition.get("value", "")
        return f"（{area}）中的（{prop}）{op_label}（{val}）"

    if kind == "format":
        prop = condition.get("property") or ""
        if condition.get("format_mode") == "segment" or condition.get("attribute") == SEGMENT_ATTRIBUTE:
            part_count = condition.get("part_count") or len(condition.get("segments") or [])
            sep = condition.get("separator_label") or condition.get("separator") or ""
            return f"（{area}）中的（{prop}），格式由（{part_count}）部分组成，段间连接符（{sep}）"
        attr_label = condition.get("attribute_label") or condition.get("attribute") or ""
        op_label = _op_label(condition, content_operators or [])
        val_labels = condition.get("value_labels")
        if isinstance(val_labels, list) and val_labels:
            val_text = "、".join(str(x) for x in val_labels)
        else:
            val = condition.get("value")
            if isinstance(val, list):
                val_text = "、".join(str(x) for x in val)
            else:
                val_text = str(val if val is not None else "")
        if condition.get("value_label") and not isinstance(condition.get("value"), list):
            val_text = str(condition.get("value_label"))
        return f"（{area}）中的（{prop}），（{attr_label}）{op_label}（{val_text}）"

    return str(condition.get("natural_language") or "")
