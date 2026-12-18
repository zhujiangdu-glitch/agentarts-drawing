# -*- coding: utf-8 -*-
"""文本区格式审核。"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from .char_types import classify_char_types, segment_matches, split_by_separator
from .message_format import format_requirement_message
from .property_expand import (
    expand_rule_by_properties,
    is_all_properties,
    resolve_drawing_properties,
)
from .style_normalize import compare_style_attribute, normalize_color, normalize_font, normalize_font_size
from .text_operators import apply_text_operator, expected_values, is_empty, operator_id, operator_label
from .text_resolver import TABLE_AREAS, area_exists, iter_table_field_rows, resolve_row_style, resolve_text_field_rows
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
) -> AuditResult:
    """区域不存在 → 跳过；区域存在但字段缺失 → 不通过（标题栏）。"""
    if not area_exists(text_areas, review_area):
        return skipped(
            rule,
            reason=f"{label} 字段不存在，跳过格式审核",
            review_area=review_area,
        )
    return failed(
        rule,
        actual_value=None,
        message=f"{label} 字段不存在",
        review_area=review_area,
    )


def _count_decimal_places(text: str) -> Optional[int]:
    s = str(text or "").strip()
    if not s:
        return None
    m = re.search(r"(\d+)\.(\d+)", s)
    if m:
        return len(m.group(2))
    if re.search(r"\d+\.\d+", s):
        return 0
    return 0


def _check_char_type_value(actual: Any, op_id: str, expected: Any) -> bool:
    types = classify_char_types("" if actual is None else str(actual))
    if isinstance(expected, list):
        expected_types = [str(x) for x in expected]
    elif expected is None:
        expected_types = []
    else:
        expected_types = [str(expected)]
    if not expected_types:
        return False
    if op_id == "contains":
        return all(t in types for t in expected_types)
    if op_id == "not_contains":
        return all(t not in types for t in expected_types)
    raise ValueError(f"字符类型不支持运算符: {op_id}")


def _check_style_attribute(
    rule: Dict[str, Any],
    text_areas: Dict[str, Any],
    attribute: str,
    row_index: int,
    actual_text: Any,
    *,
    result_row_index: Optional[int] = None,
) -> AuditResult:
    review_area = _review_area(rule)
    property_name = str(rule.get("property") or "")
    op_id = operator_id(rule)
    op_label = operator_label(rule)
    expected = expected_values(rule)
    label = _property_label(rule)
    row_idx = result_row_index if result_row_index is not None else row_index
    prefix = _row_label(row_idx) if review_area in TABLE_AREAS else label

    if attribute == "decimal_places":
        actual_count = _count_decimal_places("" if actual_text is None else str(actual_text))
        if actual_count is None:
            return failed(
                rule,
                actual_value=actual_text,
                message=f"{prefix}：{label} 无法解析小数位数",
                review_area=review_area,
                row_index=row_idx,
            )
        try:
            ok = apply_text_operator(actual_count, op_id, expected)
        except ValueError as e:
            return failed(
                rule,
                actual_value=actual_count,
                message=str(e),
                review_area=review_area,
                row_index=row_idx,
            )
        msg = format_requirement_message(
            item_label=f"{prefix} {label} 小数位数",
            op_label=op_label,
            expected=expected,
            actual=actual_count,
            ok=ok,
        )
        return (passed if ok else failed)(
            rule,
            actual_value=actual_count,
            message=msg,
            review_area=review_area,
            row_index=row_idx,
        )

    style = resolve_row_style(text_areas, review_area, property_name, row_index)
    if not style:
        return skipped(
            rule,
            reason=f"{prefix}：{label} 无样式数据（font/font_size/color），暂无法审核",
            review_area=review_area,
            row_index=row_idx,
        )

    style_key = attribute
    if attribute == "font_size" and "font_size" not in style and "font_size_pt" in style:
        style_key = "font_size_pt"
    if attribute == "color" and "color" not in style and "font_color" in style:
        style_key = "font_color"
    actual_style = style.get(style_key)
    if actual_style is None:
        return skipped(
            rule,
            reason=f"{prefix}：{label} 缺少 {attribute} 样式字段",
            review_area=review_area,
            row_index=row_idx,
        )

    display_actual = actual_style
    if attribute == "font_size":
        n = normalize_font_size(actual_style)
        if n is not None:
            display_actual = n
    elif attribute == "font":
        display_actual = normalize_font(actual_style) or actual_style
    elif attribute == "color":
        display_actual = normalize_color(actual_style) or actual_style

    try:
        ok = compare_style_attribute(attribute, actual_style, expected, op_id)
    except ValueError as e:
        return failed(
            rule,
            actual_value=display_actual,
            message=str(e),
            review_area=review_area,
            row_index=row_idx,
        )
    msg = format_requirement_message(
        item_label=f"{prefix} {label} {attribute}",
        op_label=op_label,
        expected=expected,
        actual=display_actual,
        ok=ok,
    )
    return (passed if ok else failed)(
        rule,
        actual_value=display_actual,
        message=msg,
        review_area=review_area,
        row_index=row_idx,
    )


def check_format_segment(
    rule: Dict[str, Any],
    actual_text: Any,
    *,
    row_index: Optional[int] = None,
) -> AuditResult:
    review_area = _review_area(rule)
    label = _property_label(rule)
    prefix = _row_label(row_index) if row_index is not None and review_area in TABLE_AREAS else label
    text = "" if actual_text is None else str(actual_text)
    separator = rule.get("separator")
    if separator is None:
        separator = ""
    segments = rule.get("segments") or []
    if not segments:
        return failed(
            rule,
            actual_value=text,
            message="规则缺少 segments",
            review_area=review_area,
            row_index=row_index,
        )

    parts = split_by_separator(text, str(separator))
    expected_count = int(rule.get("part_count") or len(segments))
    if len(parts) != expected_count:
        return failed(
            rule,
            actual_value=parts,
            message=f"{prefix}：{label} 分段数为 {len(parts)}，期望 {expected_count}",
            review_area=review_area,
            row_index=row_index,
        )

    failures: List[str] = []
    for i, seg in enumerate(segments):
        if not isinstance(seg, dict):
            continue
        length = int(seg.get("length") or 1)
        char_type = str(seg.get("char_type") or "")
        part = parts[i] if i < len(parts) else ""
        if not segment_matches(part, length=length, char_type=char_type):
            failures.append(f"第 {i + 1} 段「{part}」不符合长度 {length} / 类型 {char_type}")

    if failures:
        return failed(
            rule,
            actual_value=text,
            message=f"{prefix}：" + "；".join(failures),
            review_area=review_area,
            row_index=row_index,
        )
    return passed(
        rule,
        actual_value=text,
        message=f"{prefix}：{label} 格式分段符合规则",
        review_area=review_area,
        row_index=row_index,
    )


def _check_format_one_table_row(
    rule: Dict[str, Any],
    text_areas: Dict[str, Any],
    *,
    row_index: int,
    value: Any,
    has_column: bool,
) -> AuditResult:
    review_area = _review_area(rule)
    attribute = str(rule.get("attribute") or "")
    op_id = operator_id(rule)
    expected = expected_values(rule)
    label = _property_label(rule)
    prefix = _row_label(row_index)

    if not has_column:
        return failed(
            rule,
            actual_value=None,
            message=f"{prefix}：{label} 列不存在",
            review_area=review_area,
            row_index=row_index,
        )

    mode = str(rule.get("format_mode") or "")
    if mode == "segment" or attribute == "segment_left_to_right":
        return check_format_segment(rule, value, row_index=row_index)

    if attribute == "char_type":
        if is_empty(value):
            return failed(
                rule,
                actual_value=value,
                message=f"{prefix} 为空",
                review_area=review_area,
                row_index=row_index,
            )
        try:
            ok = _check_char_type_value(value, op_id, expected)
        except ValueError as e:
            return failed(
                rule,
                actual_value=value,
                message=str(e),
                review_area=review_area,
                row_index=row_index,
            )
        if not ok:
            return failed(
                rule,
                actual_value=value,
                message=(
                    f"{prefix} 字符类型 {sorted(classify_char_types(str(value)))}，"
                    f"不满足 {operator_label(rule)} {expected}"
                ),
                review_area=review_area,
                row_index=row_index,
            )
        return passed(
            rule,
            actual_value=value,
            message=f"{prefix}：{label} 格式符合规则",
            review_area=review_area,
            row_index=row_index,
        )

    return _check_style_attribute(
        rule,
        text_areas,
        attribute,
        row_index,
        value,
        result_row_index=row_index,
    )


def check_format_attribute(rule: Dict[str, Any], text_areas: Dict[str, Any]) -> List[AuditResult]:
    review_area = _review_area(rule)
    property_name = str(rule.get("property") or "")
    attribute = str(rule.get("attribute") or "")

    if not property_name or not attribute:
        return [
            failed(
                rule,
                actual_value=None,
                message="规则缺少 property 或 attribute",
                review_area=review_area,
            )
        ]

    if review_area == "title_block":
        rows = resolve_text_field_rows(text_areas, review_area, property_name)
        label = _property_label(rule)
        if not rows:
            return [_missing_field_result(rule, text_areas, review_area, label)]
        row_no, value = rows[0]
        mode = str(rule.get("format_mode") or "")
        if mode == "segment" or attribute == "segment_left_to_right":
            return [check_format_segment(rule, value)]
        if attribute == "char_type":
            op_id = operator_id(rule)
            expected = expected_values(rule)
            if is_empty(value):
                return [
                    failed(
                        rule,
                        actual_value=value,
                        message=f"{label} 为空",
                        review_area=review_area,
                    )
                ]
            try:
                ok = _check_char_type_value(value, op_id, expected)
            except ValueError as e:
                return [failed(rule, actual_value=value, message=str(e), review_area=review_area)]
            if not ok:
                return [
                    failed(
                        rule,
                        actual_value=value,
                        message=(
                            f"{label} 字符类型 {sorted(classify_char_types(str(value)))}，"
                            f"不满足 {operator_label(rule)} {expected}"
                        ),
                        review_area=review_area,
                    )
                ]
            return [
                passed(
                    rule,
                    actual_value=value,
                    message=f"{label} 格式符合规则",
                    review_area=review_area,
                )
            ]
        return [_check_style_attribute(rule, text_areas, attribute, row_no, value, result_row_index=None)]

    if not area_exists(text_areas, review_area):
        label = _property_label(rule)
        return [
            skipped(
                rule,
                reason=f"{label} 字段不存在，跳过格式审核",
                review_area=review_area,
            )
        ]

    per_row = iter_table_field_rows(text_areas, review_area, property_name)
    if not per_row:
        return [
            failed(
                rule,
                actual_value=None,
                message=f"{_property_label(rule)} 无有效数据行",
                review_area=review_area,
            )
        ]

    return [
        _check_format_one_table_row(
            rule,
            text_areas,
            row_index=row_index,
            value=value,
            has_column=has_column,
        )
        for row_index, value, has_column in per_row
    ]


def check_format(rule: Dict[str, Any], text_areas: Dict[str, Any]) -> List[AuditResult]:
    review_area = _review_area(rule)
    property_name = str(rule.get("property") or "")
    mode = str(rule.get("format_mode") or "")
    attribute = str(rule.get("attribute") or "")

    if is_all_properties(property_name):
        props = resolve_drawing_properties(text_areas, review_area)
        if not props:
            return [
                failed(
                    rule,
                    actual_value=None,
                    message="本图无可用字段，无法执行全部属性格式检查",
                    review_area=review_area,
                )
            ]
        results: List[AuditResult] = []
        for sub in expand_rule_by_properties(rule, props):
            results.extend(_check_format_single(sub, text_areas))
        return results

    return _check_format_single(rule, text_areas)


def _check_format_single(rule: Dict[str, Any], text_areas: Dict[str, Any]) -> List[AuditResult]:
    mode = str(rule.get("format_mode") or "")
    attribute = str(rule.get("attribute") or "")
    if mode == "segment" or attribute == "segment_left_to_right":
        review_area = _review_area(rule)
        property_name = str(rule.get("property") or "")
        label = _property_label(rule)

        if review_area == "title_block":
            rows = resolve_text_field_rows(text_areas, review_area, property_name)
            if not rows:
                return [_missing_field_result(rule, text_areas, review_area, label)]
            return [check_format_segment(rule, rows[0][1])]

        if not area_exists(text_areas, review_area):
            return [
                skipped(
                    rule,
                    reason=f"{label} 字段不存在，跳过格式审核",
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
        return [
            _check_format_one_table_row(
                rule,
                text_areas,
                row_index=row_index,
                value=value,
                has_column=has_column,
            )
            for row_index, value, has_column in per_row
        ]

    return check_format_attribute(rule, text_areas)
