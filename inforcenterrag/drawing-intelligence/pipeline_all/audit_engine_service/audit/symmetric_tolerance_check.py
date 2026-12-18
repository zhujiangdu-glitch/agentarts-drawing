# -*- coding: utf-8 -*-
"""对称公差结构化代码审核。"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

from .types import AuditResult, failed, passed, skipped

LIMIT_RELATIVE_BASE = "relative_base"
LIMIT_ABSOLUTE = "absolute"

_OPERATOR_LABELS = {
    "eq": "等于",
    "ne": "不等于",
    "gt": "大于",
    "gte": "大于等于",
    "lt": "小于",
    "lte": "小于等于",
}

_RELATIVE_EPS = 1e-9


def extract_symmetric_half_width(params: Dict[str, Any]) -> Optional[float]:
    """对称公差半宽 t = |upper|（与 |lower| 在对称时相等）。"""
    upper = params.get("upper_deviation_value")
    lower = params.get("lower_deviation_value")
    for raw in (upper, lower):
        if raw is None:
            continue
        try:
            return abs(float(raw))
        except (TypeError, ValueError):
            continue
    return None


def _constraints(rule: Dict[str, Any]) -> Dict[str, Any]:
    raw = rule.get("symmetric_constraints")
    return dict(raw) if isinstance(raw, dict) else {}


def _operator_label(op: str) -> str:
    return _OPERATOR_LABELS.get(str(op or "").strip(), str(op or ""))


def _compare(actual: float, expected: float, op: str) -> bool:
    if op == "eq":
        return math.isclose(actual, expected, rel_tol=0, abs_tol=_RELATIVE_EPS)
    if op == "ne":
        return not math.isclose(actual, expected, rel_tol=0, abs_tol=_RELATIVE_EPS)
    if op == "gt":
        return actual > expected
    if op == "gte":
        return actual > expected or math.isclose(actual, expected, rel_tol=0, abs_tol=_RELATIVE_EPS)
    if op == "lt":
        return actual < expected
    if op == "lte":
        return actual < expected or math.isclose(actual, expected, rel_tol=0, abs_tol=_RELATIVE_EPS)
    raise ValueError(f"unsupported operator: {op}")


def _format_ratio_percent(ratio: float) -> str:
    pct = float(ratio) * 100.0
    if math.isclose(pct, round(pct), rel_tol=0, abs_tol=1e-6):
        return f"{int(round(pct))}%"
    text = f"{pct:.4f}".rstrip("0").rstrip(".")
    return f"{text}%"


def _resolve_threshold(
    constraints: Dict[str, Any],
    *,
    base_value: Optional[float],
) -> Tuple[Optional[float], str]:
    """返回 (阈值, 阈值描述)。"""
    mode = str(constraints.get("limit_mode") or "").strip()
    if mode == LIMIT_ABSOLUTE:
        raw = constraints.get("absolute_value")
        try:
            val = float(raw)
        except (TypeError, ValueError):
            return None, ""
        return val, f"{_format_number(val)}"

    if mode == LIMIT_RELATIVE_BASE:
        if base_value is None:
            return None, ""
        try:
            ratio = float(constraints.get("ratio"))
        except (TypeError, ValueError):
            return None, ""
        threshold = float(base_value) * ratio
        return threshold, f"基本尺寸的 {_format_ratio_percent(ratio)}（{_format_number(threshold)}）"

    return None, ""


def _format_number(value: float) -> str:
    if math.isclose(value, round(value), rel_tol=0, abs_tol=1e-9):
        return str(int(round(value))) if math.isclose(value, int(round(value)), abs_tol=1e-9) else str(round(value, 6)).rstrip("0").rstrip(".")
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return text or "0"


def _requirement_summary(constraints: Dict[str, Any]) -> str:
    op = _operator_label(str(constraints.get("operator") or ""))
    mode = str(constraints.get("limit_mode") or "").strip()
    if mode == LIMIT_ABSOLUTE:
        try:
            val = float(constraints.get("absolute_value"))
        except (TypeError, ValueError):
            return f"{op}（绝对值）"
        return f"{op} {_format_number(val)}"
    if mode == LIMIT_RELATIVE_BASE:
        try:
            ratio = float(constraints.get("ratio"))
        except (TypeError, ValueError):
            return f"{op} 基本尺寸比例"
        return f"{op} 基本尺寸的 {_format_ratio_percent(ratio)}"
    return op


def check_symmetric_tolerance(
    rule: Dict[str, Any],
    params: Dict[str, Any],
) -> List[AuditResult]:
    """对单条对称公差标注执行半宽比较，返回一条合并结果。"""
    constraints = _constraints(rule)
    op = str(constraints.get("operator") or "").strip()
    mode = str(constraints.get("limit_mode") or "").strip()

    if not op or mode not in (LIMIT_RELATIVE_BASE, LIMIT_ABSOLUTE):
        return [
            failed(
                rule,
                actual_value=constraints,
                message="规则未配置完整的对称公差约束",
                dimension_type_id="dimension_tolerance",
            )
        ]

    half_width = extract_symmetric_half_width(params)
    if half_width is None:
        return [
            skipped(
                rule,
                reason="未解析到对称公差半宽，跳过审核",
                dimension_type_id="dimension_tolerance",
            )
        ]

    base_value_raw = params.get("base_value")
    try:
        base_value = float(base_value_raw) if base_value_raw is not None else None
    except (TypeError, ValueError):
        base_value = None

    if mode == LIMIT_RELATIVE_BASE and base_value is None:
        return [
            skipped(
                rule,
                reason="未解析到基本尺寸，无法按比例判定对称公差",
                dimension_type_id="dimension_tolerance",
            )
        ]

    try:
        threshold, threshold_desc = _resolve_threshold(constraints, base_value=base_value)
    except ValueError:
        threshold, threshold_desc = None, ""

    if threshold is None:
        return [
            failed(
                rule,
                actual_value=constraints,
                message="规则阈值配置无效",
                dimension_type_id="dimension_tolerance",
            )
        ]

    req = _requirement_summary(constraints)
    t_text = _format_number(half_width)

    try:
        ok = _compare(half_width, threshold, op)
    except ValueError:
        return [
            failed(
                rule,
                actual_value=half_width,
                message=f"不支持的比较运算符: {op}",
                dimension_type_id="dimension_tolerance",
            )
        ]

    if ok:
        msg = f"对称公差上下偏差值 {t_text} 满足{req}（限值 {threshold_desc or _format_number(threshold)}）"
        return [
            passed(
                rule,
                actual_value={
                    "half_width": half_width,
                    "base_value": base_value,
                    "threshold": threshold,
                },
                message=msg,
                dimension_type_id="dimension_tolerance",
            )
        ]

    msg = (
        f"对称公差上下偏差值 {t_text} 不满足{req}（限值 {threshold_desc or _format_number(threshold)}）"
    )
    return [
        failed(
            rule,
            actual_value={
                "half_width": half_width,
                "base_value": base_value,
                "threshold": threshold,
            },
            message=msg,
            dimension_type_id="dimension_tolerance",
        )
    ]
