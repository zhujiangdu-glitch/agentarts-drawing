# -*- coding: utf-8 -*-
"""审核结果数据结构。"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Dict, Optional


@dataclass
class AuditResult:
    """单条规则对单个标注属性的一次审核结论。"""

    rule_id: str = ""
    dimension_type_id: str = ""
    review_area: str = ""
    audit_item_id: str = ""
    passed: bool = False
    skipped: bool = False
    skip_reason: str = ""
    actual_value: Any = None
    message: str = ""
    suggestion: str = ""
    natural_language: str = ""
    row_index: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _suggestion(rule: Dict[str, Any]) -> str:
    return str(rule.get("modification_suggestion") or rule.get("suggestion") or "")


def skipped(
    rule: Dict[str, Any],
    *,
    reason: str,
    dimension_type_id: str = "",
    review_area: str = "",
    row_index: Optional[int] = None,
) -> AuditResult:
    return AuditResult(
        rule_id=str(rule.get("id") or ""),
        dimension_type_id=dimension_type_id or _dim_type_id(rule),
        review_area=review_area or _review_area(rule),
        audit_item_id=_audit_item_id(rule),
        passed=False,
        skipped=True,
        skip_reason=reason,
        suggestion=_suggestion(rule),
        natural_language=str(rule.get("natural_language") or ""),
        message=reason,
        row_index=row_index,
    )


def failed(
    rule: Dict[str, Any],
    *,
    actual_value: Any,
    message: str,
    dimension_type_id: str = "",
    review_area: str = "",
    row_index: Optional[int] = None,
) -> AuditResult:
    return AuditResult(
        rule_id=str(rule.get("id") or ""),
        dimension_type_id=dimension_type_id or _dim_type_id(rule),
        review_area=review_area or _review_area(rule),
        audit_item_id=_audit_item_id(rule),
        passed=False,
        skipped=False,
        actual_value=actual_value,
        message=message,
        suggestion=_suggestion(rule),
        natural_language=str(rule.get("natural_language") or ""),
        row_index=row_index,
    )


def passed(
    rule: Dict[str, Any],
    *,
    actual_value: Any,
    message: str,
    dimension_type_id: str = "",
    review_area: str = "",
    row_index: Optional[int] = None,
) -> AuditResult:
    return AuditResult(
        rule_id=str(rule.get("id") or ""),
        dimension_type_id=dimension_type_id or _dim_type_id(rule),
        review_area=review_area or _review_area(rule),
        audit_item_id=_audit_item_id(rule),
        passed=True,
        skipped=False,
        actual_value=actual_value,
        message=message,
        suggestion=_suggestion(rule),
        natural_language=str(rule.get("natural_language") or ""),
        row_index=row_index,
    )


def _dim_type_id(rule: Dict[str, Any]) -> str:
    raw = rule.get("dimensionType")
    if isinstance(raw, str):
        return raw.strip()
    if isinstance(raw, dict):
        return str(raw.get("id") or "").strip()
    return ""


def _review_area(rule: Dict[str, Any]) -> str:
    ra = rule.get("review_area")
    if isinstance(ra, str):
        return ra.strip()
    return ""


def _constraint_dict(rule: Dict[str, Any], key: str) -> Dict[str, Any]:
    raw = rule.get(key)
    return dict(raw) if isinstance(raw, dict) else {}


def _audit_item_id(rule: Dict[str, Any]) -> str:
    """报告「字段/区域」来源：各 structured 规则类型的审核项 id。"""
    aid = str((rule.get("auditItem") or {}).get("id") or "")
    if aid:
        return aid
    if rule.get("property"):
        return str(rule["property"])
    if rule.get("existence_target"):
        return str(rule["existence_target"])
    if rule.get("attribute"):
        return str(rule["attribute"])

    asym = _constraint_dict(rule, "asymmetric_constraints")
    if asym:
        left = str(asym.get("left_operand") or "").strip()
        if left:
            return left
        if str(asym.get("limit_mode") or "").strip() == "decimal_places_match":
            return "upper_deviation_value"

    sym = _constraint_dict(rule, "symmetric_constraints")
    if sym:
        # 对称公差审核半宽，与 upper/lower 偏差数值等价表征
        return "upper_deviation_value"

    fit = _constraint_dict(rule, "fit_constraints")
    if fit:
        prop = str(fit.get("fit_property") or "").strip()
        if prop:
            return f"fit_property.{prop}"
        basis = str(fit.get("basis_system") or "").strip()
        if basis:
            return f"fit_basis_system.{basis}"
        if fit.get("require_preferred"):
            return "fit_preferred"

    return ""
