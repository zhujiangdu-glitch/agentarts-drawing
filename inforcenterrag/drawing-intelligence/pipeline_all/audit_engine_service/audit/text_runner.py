# -*- coding: utf-8 -*-
"""文本区审核入口。"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Dict, List

from .area_existence_check import check_area_existence
from .content_check import check_content
from .field_existence_check import check_field_existence
from .format_check import check_format
from .text_resolver import area_exists
from .types import AuditResult, failed, skipped

TEXT_REVIEW_AREAS = frozenset({"title_block", "bom", "revisions"})
AREA_EXISTENCE_TARGETS = frozenset({"first_page_table", "every_page_table"})
FIELD_EXISTENCE_TARGETS = frozenset({"field_required"})
_AREA_LABELS = {
    "title_block": "标题栏",
    "bom": "明细栏",
    "revisions": "变更栏",
}


def _is_area_existence_kind(kind: str, target: str) -> bool:
    return kind == "area_existence" or (kind == "existence" and target in AREA_EXISTENCE_TARGETS)


def rules_for_text_area(rules: List[Dict[str, Any]], review_area: str) -> List[Dict[str, Any]]:
    return [
        r
        for r in rules
        if str(r.get("review_area") or "") == review_area and str(r.get("condition_kind") or "")
    ]


def audit_text_condition(
    rule: Dict[str, Any],
    text_areas: Dict[str, Any],
    *,
    page_1based: int = 1,
    field_library: Dict[str, Any] | None = None,
) -> List[AuditResult]:
    kind = str(rule.get("condition_kind") or rule.get("rule_category_group") or "")
    target = str(rule.get("existence_target") or "")
    review_area = str(rule.get("review_area") or "")

    # 区域不存在时：字段/内容/格式等一律跳过；区域存在性仍由专用规则判定 FAIL
    if not _is_area_existence_kind(kind, target) and not area_exists(text_areas, review_area):
        area_label = _AREA_LABELS.get(review_area, review_area)
        return [
            skipped(
                rule,
                reason=f"{area_label}不存在，跳过审核",
                review_area=review_area,
            )
        ]

    # 新分类 + 旧 existence 兼容
    if _is_area_existence_kind(kind, target):
        return [check_area_existence(rule, text_areas, page_1based=page_1based)]
    if kind == "field_required" or (kind == "existence" and target in FIELD_EXISTENCE_TARGETS):
        return check_field_existence(
            rule, text_areas, page_1based=page_1based, field_library=field_library
        )
    if kind == "existence":
        return [
            failed(
                rule,
                actual_value=target,
                message=f"未知存在性目标: {target}",
                review_area=review_area,
            )
        ]
    if kind == "content":
        return check_content(rule, text_areas)
    if kind == "format":
        return check_format(rule, text_areas)
    return [
        failed(
            rule,
            actual_value=kind,
            message=f"未知文本条件类型: {kind}",
            review_area=review_area,
        )
    ]


def run_text_audit(
    text_areas: Dict[str, Any],
    rules: List[Dict[str, Any]],
    *,
    page_1based: int = 1,
    field_library: Dict[str, Any] | None = None,
) -> List[Dict[str, Any]]:
    """对单页 text_areas 执行文本区结构化规则。"""
    results: List[AuditResult] = []
    for rule in rules:
        review_area = str(rule.get("review_area") or "")
        if review_area not in TEXT_REVIEW_AREAS:
            continue
        results.extend(
            audit_text_condition(
                rule,
                text_areas,
                page_1based=page_1based,
                field_library=field_library,
            )
        )
    return [r.to_dict() for r in results]


def _is_area_existence_result(result: Dict[str, Any]) -> bool:
    item_id = str(result.get("audit_item_id") or "")
    return item_id in AREA_EXISTENCE_TARGETS


def _attach_result_to_table_row(
    areas: Dict[str, Any],
    review_area: str,
    result: Dict[str, Any],
) -> bool:
    row_index = result.get("row_index")
    if row_index is None:
        return False
    items = areas.get(review_area) or []
    if not isinstance(row_index, int) or row_index < 0 or row_index >= len(items):
        return False
    row = items[row_index]
    if not isinstance(row, dict):
        return False
    row.setdefault("audit_results", []).append(result)
    return True


def attach_text_audit_to_areas(
    text_areas: Dict[str, Any],
    audit_results: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """将审核结果挂到对应行；区域存在性 → 区域级，字段存在性 → 行级或字段级。"""
    areas = deepcopy(text_areas or {})
    area_level: Dict[str, List[Dict[str, Any]]] = {a: [] for a in TEXT_REVIEW_AREAS}
    field_level: Dict[str, List[Dict[str, Any]]] = {a: [] for a in TEXT_REVIEW_AREAS}

    for result in audit_results or []:
        if not isinstance(result, dict):
            continue
        review_area = str(result.get("review_area") or "")
        item_id = str(result.get("audit_item_id") or "")
        if review_area not in TEXT_REVIEW_AREAS:
            continue

        if _is_area_existence_result(result):
            area_level.setdefault(review_area, []).append(result)
            continue

        attached = False
        if review_area == "title_block":
            for row in areas.get("title_block") or []:
                if not isinstance(row, dict):
                    continue
                if str(row.get("label") or "") == item_id:
                    row.setdefault("audit_results", []).append(result)
                    attached = True
        elif review_area in ("bom", "revisions"):
            if _attach_result_to_table_row(areas, review_area, result):
                attached = True
            else:
                for row in areas.get(review_area) or []:
                    if not isinstance(row, dict):
                        continue
                    if item_id in row:
                        row.setdefault("audit_results", []).append(result)
                        attached = True

        if not attached:
            field_level.setdefault(review_area, []).append(result)

    for area, results in area_level.items():
        if results:
            areas[f"{area}_audit_results"] = results
    for area, results in field_level.items():
        if results:
            areas[f"{area}_field_audit_results"] = results
    return areas
