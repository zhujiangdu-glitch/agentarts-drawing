# -*- coding: utf-8 -*-
"""文本区内容审核。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .message_format import format_requirement_message
from .property_expand import (
    expand_rule_by_properties,
    is_all_properties,
    resolve_drawing_properties,
)
from .text_operators import apply_text_operator, expected_values, is_empty, operator_id, operator_label
from .text_resolver import TABLE_AREAS, area_exists, iter_table_field_rows, resolve_text_field_rows
from .types import AuditResult, failed, passed, skipped


def _review_area(rule: Dict[str, Any]) -> str:
    return str(rule.get("review_area") or "")


def _property_label(rule: Dict[str, Any]) -> str:
    return str(rule.get("property_label") or rule.get("property") or "字段")


def _row_label(row_index: int) -> str:
    return f"第 {row_index + 1} 行"


def _missing_field_result(
    rule: Dict[str, Any],
    text_areas: Dict[str, Any],
    review_area: str,
    label: str,
    *,
    check_kind: str,
) -> AuditResult:
    """区域不存在 → 跳过；区域存在但字段缺失 → 不通过（标题栏）。"""
    if not area_exists(text_areas, review_area):
        return skipped(
            rule,
            reason=f"{label} 字段不存在，跳过{check_kind}审核",
            review_area=review_area,
        )
    return failed(
        rule,
        actual_value=None,
        message=f"{label} 字段不存在",
        review_area=review_area,
    )


def _check_content_one_row(
    rule: Dict[str, Any],
    *,
    review_area: str,
    label: str,
    op_id: str,
    op_label: str,
    expected: Any,
    value: Any,
    row_index: Optional[int] = None,
    item_prefix: Optional[str] = None,
) -> AuditResult:
    prefix = item_prefix or (label if row_index is None else _row_label(row_index))
    if is_empty(value) and op_id not in ("eq", "ne"):
        return failed(
            rule,
            actual_value=value,
            message=f"{prefix} 为空",
            review_area=review_area,
            row_index=row_index,
        )
    try:
        ok = apply_text_operator(value, op_id, expected)
    except ValueError as e:
        return failed(
            rule,
            actual_value=value,
            message=str(e),
            review_area=review_area,
            row_index=row_index,
        )
    msg = format_requirement_message(
        item_label=prefix,
        op_label=op_label,
        expected=expected,
        actual=value,
        ok=ok,
        quote_expected=True,
        quote_actual=True,
    )
    return (passed if ok else failed)(
        rule,
        actual_value=value,
        message=msg,
        review_area=review_area,
        row_index=row_index,
    )


def check_content(rule: Dict[str, Any], text_areas: Dict[str, Any]) -> List[AuditResult]:
    review_area = _review_area(rule)
    property_name = str(rule.get("property") or "")

    if is_all_properties(property_name):
        props = resolve_drawing_properties(text_areas, review_area)
        if not props:
            return [
                failed(
                    rule,
                    actual_value=None,
                    message="本图无可用字段，无法执行全部属性内容检查",
                    review_area=review_area,
                )
            ]
        results: List[AuditResult] = []
        for sub in expand_rule_by_properties(rule, props):
            results.extend(_check_content_single(sub, text_areas))
        return results

    return _check_content_single(rule, text_areas)


def _check_content_single(rule: Dict[str, Any], text_areas: Dict[str, Any]) -> List[AuditResult]:
    review_area = _review_area(rule)
    property_name = str(rule.get("property") or "")
    op_id = operator_id(rule)
    op_label = operator_label(rule)
    expected = expected_values(rule)
    label = _property_label(rule)

    if not property_name:
        return [failed(rule, actual_value=None, message="规则缺少 property", review_area=review_area)]
    if not op_id:
        return [failed(rule, actual_value=None, message="规则缺少 operator", review_area=review_area)]

    if review_area == "title_block":
        rows = resolve_text_field_rows(text_areas, review_area, property_name)
        if not rows:
            return [_missing_field_result(rule, text_areas, review_area, label, check_kind="内容")]
        return [
            _check_content_one_row(
                rule,
                review_area=review_area,
                label=label,
                op_id=op_id,
                op_label=op_label,
                expected=expected,
                value=rows[0][1],
            )
        ]

    if not area_exists(text_areas, review_area):
        return [
            skipped(
                rule,
                reason=f"{label} 字段不存在，跳过内容审核",
                review_area=review_area,
            )
        ]

    if review_area not in TABLE_AREAS:
        return [
            failed(
                rule,
                actual_value=review_area,
                message=f"未知文本区域: {review_area}",
                review_area=review_area,
            )
        ]

    per_row = iter_table_field_rows(text_areas, review_area, property_name)
    if not per_row:
        return [
            failed(
                rule,
                actual_value=None,
                message=f"{label} 无有效数据行",
                review_area=review_area,
            )
        ]

    results: List[AuditResult] = []
    for row_index, value, has_column in per_row:
        prefix = _row_label(row_index)
        if not has_column:
            results.append(
                failed(
                    rule,
                    actual_value=None,
                    message=f"{prefix}：{label} 列不存在",
                    review_area=review_area,
                    row_index=row_index,
                )
            )
            continue
        results.append(
            _check_content_one_row(
                rule,
                review_area=review_area,
                label=label,
                op_id=op_id,
                op_label=op_label,
                expected=expected,
                value=value,
                row_index=row_index,
                item_prefix=prefix,
            )
        )
    return results
