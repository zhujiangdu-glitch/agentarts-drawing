# -*- coding: utf-8 -*-
"""公差配合结构化代码审核。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from audit_engine_service.dimension_models.parse_utils import assign_hole_shaft_fit_codes

from .fit_tolerance_index import (
    FitPair,
    FitRecord,
    FitToleranceIndex,
    basis_system_label,
    fit_property_label,
    load_fit_tolerance_index,
)
from .types import AuditResult, failed, passed, skipped

_ANNOTATION_TYPE = {
    "id": "tolerance_kinds_fit_tolerance",
    "label_zh": "公差配合",
    "value": "fit_tolerance",
    "parentField": "tolerance_kinds",
}


def extract_fit_pair(params: Dict[str, Any]) -> Optional[FitPair]:
    hole = str(params.get("hole_fit_code") or "").strip()
    shaft = str(params.get("shaft_fit_code") or "").strip()
    fit_code = str(params.get("fit_code") or "").strip()
    if not hole and not shaft and fit_code:
        parts = [p.strip() for p in fit_code.split("/") if p.strip()]
        hole, shaft = assign_hole_shaft_fit_codes(parts if len(parts) > 1 else ([fit_code] if fit_code else []))
    return FitPair(hole_code=hole, shaft_code=shaft, fit_code=fit_code)


def _pair_label(pair: FitPair) -> str:
    if pair.hole_code and pair.shaft_code:
        return f"{pair.hole_code}/{pair.shaft_code}"
    if pair.fit_code:
        return pair.fit_code
    return pair.hole_code or pair.shaft_code or "—"


def _constraints(rule: Dict[str, Any]) -> Dict[str, Any]:
    raw = rule.get("fit_constraints")
    return dict(raw) if isinstance(raw, dict) else {}


def _required_constraint_labels(
    *,
    req_basis: Optional[str],
    req_property: Optional[str],
    require_preferred: bool,
) -> List[str]:
    labels: List[str] = []
    if req_basis:
        labels.append(basis_system_label(req_basis))
    if req_property:
        labels.append(fit_property_label(req_property))
    if require_preferred:
        labels.append("国标优选配合")
    return labels


def _eval_basis_system(
    *,
    required: str,
    record: FitRecord,
) -> Tuple[bool, str, str]:
    label = basis_system_label(required)
    ok = record.basis_system == required
    if ok:
        return True, "", f"满足{label}"
    actual = basis_system_label(record.basis_system)
    return False, f"要求{label}，实际为{actual}", ""


def _eval_fit_property(
    *,
    required: str,
    record: FitRecord,
) -> Tuple[bool, str, str]:
    label = fit_property_label(required)
    ok = record.fit_property == required
    if ok:
        return True, "", f"满足{label}"
    actual = fit_property_label(record.fit_property)
    return False, f"要求{label}，实际为{actual}", ""


def _eval_preferred(*, record: FitRecord) -> Tuple[bool, str, str]:
    if record.preferred:
        return True, "", "满足国标优选配合"
    return False, "不满足国标优选配合要求", ""


def _failures_when_unmatched(
    *,
    req_basis: Optional[str],
    req_property: Optional[str],
    require_preferred: bool,
) -> List[str]:
    """查表无记录时，按规则配置的约束逐项标记为不满足。"""
    failures: List[str] = []
    if req_basis:
        failures.append(f"不满足{basis_system_label(req_basis)}要求")
    if req_property:
        failures.append(f"不满足{fit_property_label(req_property)}要求")
    if require_preferred:
        failures.append("不满足国标优选配合要求")
    return failures


def check_fit_tolerance(
    rule: Dict[str, Any],
    params: Dict[str, Any],
    *,
    index: FitToleranceIndex | None = None,
) -> List[AuditResult]:
    """按 fit_constraints 对单条标注执行公差配合审核，合并为一条结果。"""
    constraints = _constraints(rule)
    req_basis = str(constraints.get("basis_system") or "").strip() or None
    req_property = str(constraints.get("fit_property") or "").strip() or None
    require_preferred = bool(constraints.get("require_preferred"))

    if not req_basis and not req_property and not require_preferred:
        return [
            failed(
                rule,
                actual_value=constraints,
                message="规则未配置任何公差配合约束",
                dimension_type_id="dimension_tolerance",
            )
        ]

    pair = extract_fit_pair(params)
    if pair is None or (not pair.hole_code and not pair.shaft_code):
        return [
            skipped(
                rule,
                reason="未解析到孔/轴配合代号，跳过公差配合审核",
                dimension_type_id="dimension_tolerance",
            )
        ]
    if not pair.hole_code or not pair.shaft_code:
        return [
            skipped(
                rule,
                reason=f"仅解析到单侧代号（{_pair_label(pair)}），无法查表判定配合，跳过",
                dimension_type_id="dimension_tolerance",
            )
        ]

    table = index or load_fit_tolerance_index()
    record = table.lookup_pair(pair)
    pair_s = _pair_label(pair)
    required_labels = _required_constraint_labels(
        req_basis=req_basis,
        req_property=req_property,
        require_preferred=require_preferred,
    )
    req_summary = "、".join(required_labels)

    if record is None:
        failures = _failures_when_unmatched(
            req_basis=req_basis,
            req_property=req_property,
            require_preferred=require_preferred,
        )
        detail = "；".join(failures)
        return [
            failed(
                rule,
                actual_value=pair_s,
                message=f"配合 {pair_s} 不符合公差配合要求（{req_summary}）：{detail}",
                dimension_type_id="dimension_tolerance",
            )
        ]

    failures: List[str] = []
    passes: List[str] = []
    if req_basis:
        ok, fail_msg, pass_msg = _eval_basis_system(required=req_basis, record=record)
        if ok:
            passes.append(pass_msg)
        else:
            failures.append(fail_msg)
    if req_property:
        ok, fail_msg, pass_msg = _eval_fit_property(required=req_property, record=record)
        if ok:
            passes.append(pass_msg)
        else:
            failures.append(fail_msg)
    if require_preferred:
        ok, fail_msg, pass_msg = _eval_preferred(record=record)
        if ok:
            passes.append(pass_msg)
        else:
            failures.append(fail_msg)

    if failures:
        detail = "；".join([*passes, *failures])
        return [
            failed(
                rule,
                actual_value={
                    "pair": pair_s,
                    "basis_system": record.basis_system,
                    "fit_property": record.fit_property,
                    "preferred": record.preferred,
                },
                message=f"配合 {pair_s} 不符合公差配合要求（{req_summary}）：{detail}",
                dimension_type_id="dimension_tolerance",
            )
        ]

    return [
        passed(
            rule,
            actual_value={
                "pair": pair_s,
                "basis_system": record.basis_system,
                "fit_property": record.fit_property,
                "preferred": record.preferred,
            },
            message=f"配合 {pair_s} 符合公差配合要求（{req_summary}）",
            dimension_type_id="dimension_tolerance",
        )
    ]
