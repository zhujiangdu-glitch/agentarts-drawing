# -*- coding: utf-8 -*-
"""非对称公差结构化代码审核。"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Tuple

from .types import AuditResult, failed, passed, skipped

LIMIT_RELATIVE_PARAM = "relative_param"
LIMIT_ABSOLUTE = "absolute"
LIMIT_DECIMAL_PLACES_MATCH = "decimal_places_match"

_OPERATOR_LABELS = {
    "eq": "等于",
    "ne": "不等于",
    "gt": "大于",
    "gte": "大于等于",
    "lt": "小于",
    "lte": "小于等于",
}

_OPERAND_LABELS = {
    "upper_deviation_value": "上偏差数值",
    "lower_deviation_value": "下偏差数值",
    "upper_deviation_abs": "上偏差绝对值",
    "lower_deviation_abs": "下偏差绝对值",
    "base_value": "基本尺寸",
}

_RELATIVE_EPS = 1e-9
_ZERO_EPS = 1e-9


def _constraints(rule: Dict[str, Any]) -> Dict[str, Any]:
    raw = rule.get("asymmetric_constraints")
    return dict(raw) if isinstance(raw, dict) else {}


def _operator_label(op: str) -> str:
    return _OPERATOR_LABELS.get(str(op or "").strip(), str(op or ""))


def _operand_label(operand: str) -> str:
    return _OPERAND_LABELS.get(str(operand or "").strip(), str(operand or ""))


def _to_float(raw: Any) -> Optional[float]:
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _resolve_operand(params: Dict[str, Any], operand: str) -> Optional[float]:
    key = str(operand or "").strip()
    if key == "upper_deviation_value":
        return _to_float(params.get("upper_deviation_value"))
    if key == "lower_deviation_value":
        return _to_float(params.get("lower_deviation_value"))
    if key == "upper_deviation_abs":
        val = _to_float(params.get("upper_deviation_value"))
        return abs(val) if val is not None else None
    if key == "lower_deviation_abs":
        val = _to_float(params.get("lower_deviation_value"))
        return abs(val) if val is not None else None
    if key == "base_value":
        return _to_float(params.get("base_value"))
    return None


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


def _format_number(value: float) -> str:
    if math.isclose(value, round(value), rel_tol=0, abs_tol=1e-9):
        if math.isclose(value, int(round(value)), abs_tol=1e-9):
            return str(int(round(value)))
        return str(round(value, 6)).rstrip("0").rstrip(".")
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return text or "0"


def _format_ratio_percent(ratio: float) -> str:
    pct = float(ratio) * 100.0
    if math.isclose(pct, round(pct), rel_tol=0, abs_tol=1e-6):
        return f"{int(round(pct))}%"
    text = f"{pct:.4f}".rstrip("0").rstrip(".")
    return f"{text}%"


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


def _is_non_zero(value: Optional[float]) -> bool:
    if value is None:
        return False
    return abs(float(value)) > _ZERO_EPS


def _resolve_threshold(
    constraints: Dict[str, Any],
    params: Dict[str, Any],
) -> Tuple[Optional[float], str]:
    mode = str(constraints.get("limit_mode") or "").strip()
    if mode == LIMIT_ABSOLUTE:
        try:
            val = float(constraints.get("absolute_value"))
        except (TypeError, ValueError):
            return None, ""
        return val, _format_number(val)

    if mode == LIMIT_RELATIVE_PARAM:
        right_operand = str(constraints.get("right_operand") or "").strip()
        right_val = _resolve_operand(params, right_operand)
        if right_val is None:
            return None, ""
        try:
            ratio = float(constraints.get("ratio"))
        except (TypeError, ValueError):
            return None, ""
        threshold = float(right_val) * ratio
        right_label = _operand_label(right_operand)
        return (
            threshold,
            f"{right_label} 的 {_format_ratio_percent(ratio)}（{_format_number(threshold)}）",
        )
    return None, ""


def _requirement_summary(constraints: Dict[str, Any]) -> str:
    op = _operator_label(str(constraints.get("operator") or ""))
    left = _operand_label(str(constraints.get("left_operand") or ""))
    mode = str(constraints.get("limit_mode") or "").strip()
    if mode == LIMIT_ABSOLUTE:
        try:
            val = float(constraints.get("absolute_value"))
        except (TypeError, ValueError):
            return f"{left}{op}（绝对值）"
        return f"{left}{op}{_format_number(val)}"
    if mode == LIMIT_RELATIVE_PARAM:
        right = _operand_label(str(constraints.get("right_operand") or ""))
        try:
            ratio = float(constraints.get("ratio"))
        except (TypeError, ValueError):
            return f"{left}{op}{right}"
        return f"{left}{op}{right} 的 {_format_ratio_percent(ratio)}"
    if mode == LIMIT_DECIMAL_PLACES_MATCH:
        return "上、下偏差均不为 0 时小数位数须一致"
    return op


def _check_decimal_places_match(
    rule: Dict[str, Any],
    params: Dict[str, Any],
) -> List[AuditResult]:
    upper_val = _to_float(params.get("upper_deviation_value"))
    lower_val = _to_float(params.get("lower_deviation_value"))
    if not (_is_non_zero(upper_val) and _is_non_zero(lower_val)):
        return [
            skipped(
                rule,
                reason="上、下偏差并非均非 0，跳过小数位数一致审核",
                dimension_type_id="dimension_tolerance",
            )
        ]

    upper_text = str(params.get("upper_deviation") or "")
    lower_text = str(params.get("lower_deviation") or "")
    upper_places = _count_decimal_places(upper_text)
    lower_places = _count_decimal_places(lower_text)
    if upper_places is None or lower_places is None:
        return [
            skipped(
                rule,
                reason="无法从原文解析上、下偏差小数位数，跳过审核",
                dimension_type_id="dimension_tolerance",
            )
        ]

    if upper_places == lower_places:
        msg = (
            f"非对称公差上偏差「{upper_text}」与下偏差「{lower_text}」"
            f"小数位数一致（均为 {upper_places} 位）"
        )
        return [
            passed(
                rule,
                actual_value={
                    "upper_deviation": upper_text,
                    "lower_deviation": lower_text,
                    "upper_decimal_places": upper_places,
                    "lower_decimal_places": lower_places,
                },
                message=msg,
                dimension_type_id="dimension_tolerance",
            )
        ]

    msg = (
        f"非对称公差上偏差「{upper_text}」（{upper_places} 位小数）"
        f"与下偏差「{lower_text}」（{lower_places} 位小数）小数位数不一致"
    )
    return [
        failed(
            rule,
            actual_value={
                "upper_deviation": upper_text,
                "lower_deviation": lower_text,
                "upper_decimal_places": upper_places,
                "lower_decimal_places": lower_places,
            },
            message=msg,
            dimension_type_id="dimension_tolerance",
        )
    ]


def check_asymmetric_tolerance(
    rule: Dict[str, Any],
    params: Dict[str, Any],
) -> List[AuditResult]:
    """对单条非对称公差标注执行结构化比较，返回一条合并结果。"""
    constraints = _constraints(rule)
    mode = str(constraints.get("limit_mode") or "").strip()

    if mode == LIMIT_DECIMAL_PLACES_MATCH:
        return _check_decimal_places_match(rule, params)

    op = str(constraints.get("operator") or "").strip()
    left_operand = str(constraints.get("left_operand") or "").strip()
    if not op or not left_operand or mode not in (LIMIT_RELATIVE_PARAM, LIMIT_ABSOLUTE):
        return [
            failed(
                rule,
                actual_value=constraints,
                message="规则未配置完整的非对称公差约束",
                dimension_type_id="dimension_tolerance",
            )
        ]

    left_val = _resolve_operand(params, left_operand)
    if left_val is None:
        return [
            skipped(
                rule,
                reason=f"未解析到{_operand_label(left_operand)}，跳过审核",
                dimension_type_id="dimension_tolerance",
            )
        ]

    if mode == LIMIT_RELATIVE_PARAM:
        right_operand = str(constraints.get("right_operand") or "").strip()
        if not right_operand:
            return [
                failed(
                    rule,
                    actual_value=constraints,
                    message="相对参数规则未配置右操作数",
                    dimension_type_id="dimension_tolerance",
                )
            ]
        if _resolve_operand(params, right_operand) is None:
            return [
                skipped(
                    rule,
                    reason=f"未解析到{_operand_label(right_operand)}，跳过审核",
                    dimension_type_id="dimension_tolerance",
                )
            ]

    threshold, threshold_desc = _resolve_threshold(constraints, params)
    if threshold is None:
        return [
            failed(
                rule,
                actual_value=constraints,
                message="规则阈值配置无效或右端参数缺失",
                dimension_type_id="dimension_tolerance",
            )
        ]

    req = _requirement_summary(constraints)
    left_text = _format_number(left_val)

    try:
        ok = _compare(left_val, threshold, op)
    except ValueError:
        return [
            failed(
                rule,
                actual_value=left_val,
                message=f"不支持的比较运算符: {op}",
                dimension_type_id="dimension_tolerance",
            )
        ]

    if ok:
        msg = f"非对称公差 {_operand_label(left_operand)} {left_text} 满足{req}（限值 {threshold_desc or _format_number(threshold)}）"
        return [
            passed(
                rule,
                actual_value={
                    "left_operand": left_operand,
                    "left_value": left_val,
                    "threshold": threshold,
                },
                message=msg,
                dimension_type_id="dimension_tolerance",
            )
        ]

    msg = f"非对称公差 {_operand_label(left_operand)} {left_text} 不满足{req}（限值 {threshold_desc or _format_number(threshold)}）"
    return [
        failed(
            rule,
            actual_value={
                "left_operand": left_operand,
                "left_value": left_val,
                "threshold": threshold,
            },
            message=msg,
            dimension_type_id="dimension_tolerance",
        )
    ]
