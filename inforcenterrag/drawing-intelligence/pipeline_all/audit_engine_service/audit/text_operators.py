# -*- coding: utf-8 -*-
"""文本比较运算符。"""

from __future__ import annotations

from typing import Any, List, Union


def is_empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and value.strip() == "":
        return True
    return False


def apply_text_operator(actual: Any, op_id: str, expected: Any) -> bool:
    """eq / ne / contains / not_contains / not_empty。"""
    op = str(op_id or "").strip()
    if op == "not_empty":
        return not is_empty(actual)

    actual_str = "" if actual is None else str(actual)
    if op in ("eq", "ne"):
        expected_str = "" if expected is None else str(expected)
        if op == "eq":
            return actual_str == expected_str
        return actual_str != expected_str

    if op in ("contains", "not_contains"):
        if isinstance(expected, list):
            needles = [str(x) for x in expected if str(x)]
        elif expected is None:
            needles = []
        else:
            needles = [str(expected)]
        if not needles:
            return False
        if op == "contains":
            return any(n in actual_str for n in needles)
        return all(n not in actual_str for n in needles)

    raise ValueError(f"不支持的文本运算符: {op_id}")


def operator_label(rule: dict) -> str:
    op = rule.get("operator")
    if isinstance(op, dict):
        return str(op.get("label_zh") or op.get("id") or "")
    return str(op or "")


def operator_id(rule: dict) -> str:
    op = rule.get("operator")
    if isinstance(op, dict):
        return str(op.get("id") or "")
    return str(op or "")


def expected_values(rule: dict) -> Union[str, List[str], None]:
    raw = rule.get("value")
    if isinstance(raw, list):
        return [str(v) for v in raw]
    return raw
