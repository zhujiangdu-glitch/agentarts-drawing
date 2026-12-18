# -*- coding: utf-8 -*-
"""绘图区文本型审核参数比较（如螺纹公差带）。"""

from __future__ import annotations

from typing import Any, Dict, List

from .message_format import format_requirement_message
from .text_operators import apply_text_operator, is_empty
from .types import AuditResult, failed, passed, skipped

_SKIP_ON_EMPTY_OPS = frozenset({"eq", "ne", "contains", "not_contains"})


def _expected_display(rule: Dict[str, Any]) -> str:
    raw = rule.get("value")
    labels = rule.get("valueLabels")
    if isinstance(labels, list) and labels:
        return "、".join(str(x) for x in labels)
    if isinstance(raw, list):
        return "、".join(str(x) for x in raw)
    if raw is None:
        return ""
    return str(raw)


def check_text(
    actual: Any,
    rule: Dict[str, Any],
    *,
    dimension_type_id: str = "",
) -> AuditResult:
    """
    执行文本比较。

    支持运算符：eq, ne, contains, not_contains, empty, not_empty。
    """
    op = str((rule.get("operator") or {}).get("id") or "")
    item_label = str((rule.get("auditItem") or {}).get("label_zh") or "参数")
    op_label = str((rule.get("operator") or {}).get("label_zh") or op)
    expected_text = _expected_display(rule)

    if op == "empty":
        ok = is_empty(actual)
        msg = f"{item_label} 为空" if ok else f"{item_label} 不为空（实际 {actual}）"
        return (passed if ok else failed)(
            rule,
            actual_value=actual,
            message=msg,
            dimension_type_id=dimension_type_id,
        )

    if op == "not_empty":
        ok = not is_empty(actual)
        msg = f"{item_label} 不为空" if ok else f"{item_label} 为空"
        return (passed if ok else failed)(
            rule,
            actual_value=actual,
            message=msg,
            dimension_type_id=dimension_type_id,
        )

    if is_empty(actual):
        if op in _SKIP_ON_EMPTY_OPS:
            return skipped(
                rule,
                reason=f"{item_label} 未解析出有效文本，跳过比较",
                dimension_type_id=dimension_type_id,
            )
        return failed(
            rule,
            actual_value=actual,
            message=f"{item_label} 无有效文本，无法比较",
            dimension_type_id=dimension_type_id,
        )

    actual_str = str(actual)
    try:
        ok = apply_text_operator(actual, op, rule.get("value"))
    except ValueError:
        return failed(
            rule,
            actual_value=actual,
            message=f"不支持的文本运算符: {op}",
            dimension_type_id=dimension_type_id,
        )

    msg = format_requirement_message(
        item_label=item_label,
        op_label=op_label,
        expected=expected_text,
        actual=actual_str,
        ok=ok,
    )
    return (passed if ok else failed)(
        rule,
        actual_value=actual,
        message=msg,
        dimension_type_id=dimension_type_id,
    )
