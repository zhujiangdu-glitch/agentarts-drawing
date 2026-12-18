# -*- coding: utf-8 -*-
"""规则与标注解析参数之间的匹配、取值。"""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from .segment_resolve import (
    HOLE_FEATURE_KIND_FIELD,
    LEGACY_HOLE_MACHINING_TYPE_FIELD,
    hole_has_feature_kind,
    normalize_hole_feature_kind,
)

# 带「指定标注类型」的尺寸：规则 annotationType.value 对应 params 中的特征种类
ANNOTATION_CONTEXT_FIELD: Dict[str, str] = {
    "hole": HOLE_FEATURE_KIND_FIELD,
    "geometric_tolerance": "tolerance_feature",
    "center_hole": "center_hole_type",
    # 列表字段：规则单选一标签，标注含该标签即匹配（可对称+配合并存）
    "dimension_tolerance": "tolerance_kinds",
}

# 旧规则 saved_rules 中 annotationType 可能仍引用旧 parentField
HOLE_CONTEXT_FIELD_ALIASES = frozenset(
    {HOLE_FEATURE_KIND_FIELD, LEGACY_HOLE_MACHINING_TYPE_FIELD}
)


def dimension_type_id(rule: Dict[str, Any]) -> str:
    raw = rule.get("dimensionType")
    if isinstance(raw, str):
        return raw.strip()
    if isinstance(raw, dict):
        return str(raw.get("id") or "").strip()
    return ""


def audit_item_id(rule: Dict[str, Any]) -> str:
    return str((rule.get("auditItem") or {}).get("id") or "")


def audit_item_type(rule: Dict[str, Any]) -> str:
    return str((rule.get("auditItem") or {}).get("type") or "")


def rules_for_dimension(rules: list[Dict[str, Any]], dim_id: str) -> list[Dict[str, Any]]:
    """筛出适用于某尺寸类型的规则。"""
    return [r for r in rules if dimension_type_id(r) == dim_id]


def _hole_annotation_feature(rule: Dict[str, Any]) -> str:
    annotation = rule.get("annotationType") or {}
    return normalize_hole_feature_kind(str(annotation.get("value") or ""))


def rule_applies(
    rule: Dict[str, Any],
    *,
    dim_id: str,
    params: Dict[str, Any],
) -> Tuple[bool, str]:
    """
    判断规则是否适用于当前标注的参数上下文。

    Returns
    -------
    (True, "")  适用
    (False, reason)  不适用（跳过，不算失败）
    """
    if dimension_type_id(rule) != dim_id:
        return False, "尺寸类型不匹配"

    annotation = rule.get("annotationType")
    if not annotation:
        return True, ""

    if dim_id == "hole":
        expected = _hole_annotation_feature(rule)
        if not expected:
            return False, "规则未指定孔标注类型"
        if not hole_has_feature_kind(params, expected):
            actual = params.get("feature_kinds") or []
            return False, f"孔标注类型不匹配（期望含 {expected}，实际 {actual}）"
        return True, ""

    ctx_field = ANNOTATION_CONTEXT_FIELD.get(dim_id)
    if not ctx_field:
        return False, "规则含标注类型条件，但该尺寸类型未配置上下文字段"

    expected = str(annotation.get("value") or "").strip()
    if not expected:
        return False, "规则未指定标注类型"
    actual = params.get(ctx_field)
    # 列表上下文字段（如 tolerance_kinds）：期望值在列表中即匹配
    if isinstance(actual, list):
        actual_list = [str(x).strip() for x in actual if str(x).strip()]
        if expected not in actual_list:
            return False, f"标注类型不匹配（期望含 {expected}，实际 {actual_list}）"
        return True, ""
    actual_s = "" if actual is None else str(actual).strip()
    if actual_s != expected:
        return False, f"标注类型不匹配（期望 {expected}，实际 {actual_s}）"

    return True, ""


def get_audit_value(rule: Dict[str, Any], params: Dict[str, Any]) -> Optional[Any]:
    """按规则 auditItem.id 从解析参数中取值（无 schema 映射时的回退）。"""
    key = audit_item_id(rule)
    if not key:
        return None
    return params.get(key)
