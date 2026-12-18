# -*- coding: utf-8 -*-
"""文本区字段存在性审核（字段/列是否存在且非空）。"""

from __future__ import annotations

from typing import Any, Dict, List

from .property_expand import (
    expand_rule_by_properties,
    is_all_properties,
    resolve_library_properties,
)
from .text_operators import is_empty
from .text_resolver import TABLE_AREAS, area_exists, iter_table_field_rows, resolve_text_field_rows
from .types import AuditResult, failed, passed, skipped

_AREA_LABELS = {
    "title_block": "标题栏",
    "bom": "明细栏",
    "revisions": "变更栏",
}


def _review_area(rule: Dict[str, Any]) -> str:
    return str(rule.get("review_area") or "")


def _target_label(rule: Dict[str, Any]) -> str:
    return str(rule.get("target_label") or rule.get("property") or rule.get("existence_target") or "检查项")


def _row_label(row_index: int) -> str:
    return f"第 {row_index + 1} 行"


def check_field_existence(
    rule: Dict[str, Any],
    text_areas: Dict[str, Any],
    *,
    page_1based: int = 1,
    field_library: Dict[str, Any] | None = None,
) -> List[AuditResult]:
    """字段存在性：field_required。表格区按行输出结果。"""
    del page_1based  # 字段检查按页数据本身判定，不做首页限定

    review_area = _review_area(rule)
    target = str(rule.get("existence_target") or "")
    property_name = str(rule.get("property") or "")

    if target != "field_required":
        return [
            failed(
                rule,
                actual_value=target,
                message=f"非字段存在性目标: {target}",
                review_area=review_area,
            )
        ]

    if is_all_properties(property_name):
        props = resolve_library_properties(field_library, review_area)
        if not props:
            return [
                failed(
                    rule,
                    actual_value=None,
                    message="字段库不可用或为空，无法执行全部属性存在性检查",
                    review_area=review_area,
                )
            ]
        results: List[AuditResult] = []
        for sub in expand_rule_by_properties(rule, props):
            results.extend(_check_field_existence_single(sub, text_areas))
        return results

    return _check_field_existence_single(rule, text_areas, field_library=field_library)


def _check_field_existence_single(
    rule: Dict[str, Any],
    text_areas: Dict[str, Any],
    *,
    field_library: Dict[str, Any] | None = None,
) -> List[AuditResult]:
    del field_library

    review_area = _review_area(rule)
    target = str(rule.get("existence_target") or "")
    label = _target_label(rule)

    if target != "field_required":
        return [
            failed(
                rule,
                actual_value=target,
                message=f"非字段存在性目标: {target}",
                review_area=review_area,
            )
        ]

    property_name = str(rule.get("property") or "")
    if not property_name:
        return [
            failed(
                rule,
                actual_value=None,
                message="规则缺少 property",
                review_area=review_area,
            )
        ]

    if not area_exists(text_areas, review_area):
        area_label = _AREA_LABELS.get(review_area, review_area)
        return [
            skipped(
                rule,
                reason=f"{area_label}不存在，跳过字段检查",
                review_area=review_area,
            )
        ]

    if review_area == "title_block":
        rows = resolve_text_field_rows(text_areas, review_area, property_name)
        if not rows:
            return [
                failed(
                    rule,
                    actual_value=None,
                    message=f"{label} 字段不存在",
                    review_area=review_area,
                )
            ]
        _, value = rows[0]
        ok = not is_empty(value)
        msg = f"{label} 已填写" if ok else f"{label} 为空"
        return [
            (passed if ok else failed)(
                rule,
                actual_value=value,
                message=msg,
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
        if is_empty(value):
            results.append(
                failed(
                    rule,
                    actual_value=value,
                    message=f"{prefix}：{label} 为空",
                    review_area=review_area,
                    row_index=row_index,
                )
            )
        else:
            results.append(
                passed(
                    rule,
                    actual_value=value,
                    message=f"{prefix}：{label} 已填写",
                    review_area=review_area,
                    row_index=row_index,
                )
            )
    return results
