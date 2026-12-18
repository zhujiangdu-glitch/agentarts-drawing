# -*- coding: utf-8 -*-
"""文本区区域存在性审核（版式：首页/每页是否有该区域）。"""

from __future__ import annotations

from typing import Any, Dict

from .text_resolver import area_exists
from .types import AuditResult, failed, passed, skipped


def _review_area(rule: Dict[str, Any]) -> str:
    return str(rule.get("review_area") or "")


def _target_label(rule: Dict[str, Any]) -> str:
    return str(rule.get("target_label") or rule.get("property") or rule.get("existence_target") or "检查项")


def check_area_existence(
    rule: Dict[str, Any],
    text_areas: Dict[str, Any],
    *,
    page_1based: int = 1,
) -> AuditResult:
    """区域存在性：first_page_table / every_page_table（有区域即可，不要求有内容）。"""
    review_area = _review_area(rule)
    target = str(rule.get("existence_target") or "")
    label = _target_label(rule)

    if target == "first_page_table":
        if page_1based != 1:
            return skipped(
                rule,
                reason=f"仅首页检查：当前为第 {page_1based} 页",
                review_area=review_area,
            )
        ok = area_exists(text_areas, review_area)
        msg = f"{label}已包含" if ok else f"{label}未包含"
        return (passed if ok else failed)(
            rule,
            actual_value=ok,
            message=msg,
            review_area=review_area,
        )

    if target == "every_page_table":
        ok = area_exists(text_areas, review_area)
        msg = f"{label}已包含" if ok else f"{label}未包含"
        return (passed if ok else failed)(
            rule,
            actual_value=ok,
            message=msg,
            review_area=review_area,
        )

    return failed(
        rule,
        actual_value=target,
        message=f"非区域存在性目标: {target}",
        review_area=review_area,
    )
