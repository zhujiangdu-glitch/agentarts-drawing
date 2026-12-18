# -*- coding: utf-8 -*-
"""审核结果说明文案：要求 / 实际 / 是否符合。"""

from __future__ import annotations

from typing import Any


def _display(value: Any) -> str:
    if value is None:
        return "（空）"
    if isinstance(value, list):
        return "、".join(str(x) for x in value)
    return str(value)


def format_requirement_message(
    *,
    item_label: str,
    op_label: str,
    expected: Any,
    actual: Any,
    ok: bool,
    quote_expected: bool = False,
    quote_actual: bool = False,
) -> str:
    """统一比较类说明：要求{运算符}{期望}，实际{取值}，符合/不符合规则。"""
    exp = _display(expected)
    act = _display(actual)
    if quote_expected:
        exp = f"「{exp}」"
    if quote_actual:
        act = f"「{act}」"
    status = "符合" if ok else "不符合"
    op = str(op_label or "").strip()
    if op:
        return f"{item_label} 要求{op} {exp}，实际 {act}，{status}规则"
    return f"{item_label} 要求 {exp}，实际 {act}，{status}规则"
