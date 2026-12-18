# -*- coding: utf-8 -*-
"""数值型审核：比较运算符。"""

from __future__ import annotations

from typing import Any, Dict

from .message_format import format_requirement_message
from .types import AuditResult, failed, passed, skipped

_SKIP_ON_EMPTY_OPS = frozenset({"eq", "ne", "gt", "gte", "lt", "lte"})


def _is_empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and value.strip() == "":
        return True
    return False


def check_numeric(
    actual: Any,
    rule: Dict[str, Any],
    *,
    dimension_type_id: str = "",
) -> AuditResult:
    """
    执行数值比较。

    支持运算符：eq, ne, gt, gte, lt, lte, empty, not_empty。
    """
    op = str((rule.get("operator") or {}).get("id") or "")
    expected = rule.get("value")
    item_label = str((rule.get("auditItem") or {}).get("label_zh") or "参数")
    op_label = str((rule.get("operator") or {}).get("label_zh") or op)

    if op == "empty":
        ok = _is_empty(actual)
        msg = f"{item_label} 为空" if ok else f"{item_label} 不为空（实际 {actual}）"
        return (passed if ok else failed)(
            rule,
            actual_value=actual,
            message=msg,
            dimension_type_id=dimension_type_id,
        )

    if op == "not_empty":
        ok = not _is_empty(actual)
        msg = f"{item_label} 不为空" if ok else f"{item_label} 为空"
        return (passed if ok else failed)(
            rule,
            actual_value=actual,
            message=msg,
            dimension_type_id=dimension_type_id,
        )

    if _is_empty(actual):
        if op in _SKIP_ON_EMPTY_OPS:
            reason = f"{item_label} 未解析出有效数值，跳过比较"
            return skipped(
                rule,
                reason=reason,
                dimension_type_id=dimension_type_id,
            )
        return failed(
            rule,
            actual_value=actual,
            message=f"{item_label} 无有效数值，无法比较",
            dimension_type_id=dimension_type_id,
        )

    try:
        actual_num = float(actual)
        expected_num = float(expected)
    except (TypeError, ValueError):
        return failed(
            rule,
            actual_value=actual,
            message=f"{item_label} 或规则阈值不是有效数值",
            dimension_type_id=dimension_type_id,
        )

    if op == "eq":
        ok = actual_num == expected_num
    elif op == "ne":
        ok = actual_num != expected_num
    elif op == "gt":
        ok = actual_num > expected_num
    elif op == "gte":
        ok = actual_num >= expected_num
    elif op == "lt":
        ok = actual_num < expected_num
    elif op == "lte":
        ok = actual_num <= expected_num
    else:
        return failed(
            rule,
            actual_value=actual,
            message=f"不支持的数值运算符: {op}",
            dimension_type_id=dimension_type_id,
        )

    msg = format_requirement_message(
        item_label=item_label,
        op_label=op_label,
        expected=expected_num,
        actual=actual_num,
        ok=ok,
    )
    return (passed if ok else failed)(
        rule,
        actual_value=actual,
        message=msg,
        dimension_type_id=dimension_type_id,
    )
