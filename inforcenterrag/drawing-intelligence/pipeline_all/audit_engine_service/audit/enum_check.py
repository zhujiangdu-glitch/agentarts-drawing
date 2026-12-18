# -*- coding: utf-8 -*-
"""枚举型审核：仅支持 包含 / 不包含。"""

from __future__ import annotations

from typing import Any, Dict, List

from .message_format import format_requirement_message
from .types import AuditResult, failed, passed


def check_enum(
    actual: Any,
    rule: Dict[str, Any],
    *,
    dimension_type_id: str = "",
) -> AuditResult:
    """
    执行枚举比较。

    仅支持 operator.id：contains（包含）、not_contains（不包含）。
    rule.value 为允许的 enum value 列表。
    """
    op = str((rule.get("operator") or {}).get("id") or "")
    item_label = str((rule.get("auditItem") or {}).get("label_zh") or "参数")
    op_label = str((rule.get("operator") or {}).get("label_zh") or op)

    allowed: List[str] = []
    raw = rule.get("value")
    if isinstance(raw, list):
        allowed = [str(v) for v in raw]
    elif raw is not None and str(raw).strip() != "":
        allowed = [str(raw)]

    if actual is None or (not isinstance(actual, list) and str(actual).strip() == ""):
        return failed(
            rule,
            actual_value=actual,
            message=f"{item_label} 无有效枚举值，无法审核",
            dimension_type_id=dimension_type_id,
        )

    if isinstance(actual, list):
        actual_set = {str(v) for v in actual}
        if op == "contains":
            ok = any(a in actual_set for a in allowed)
        elif op == "not_contains":
            ok = not any(a in actual_set for a in allowed)
        else:
            return failed(
                rule,
                actual_value=actual,
                message=f"枚举审核仅支持「包含/不包含」，当前运算符: {op}",
                dimension_type_id=dimension_type_id,
            )
        labels = rule.get("valueLabels") or allowed
        target_text = "、".join(str(x) for x in labels)
        actual_text = "、".join(sorted(actual_set))
        msg = format_requirement_message(
            item_label=item_label,
            op_label=op_label,
            expected=target_text,
            actual=actual_text,
            ok=ok,
        )
        return (passed if ok else failed)(
            rule,
            actual_value=actual,
            message=msg,
            dimension_type_id=dimension_type_id,
        )

    actual_str = str(actual)
    in_set = actual_str in allowed

    if op == "contains":
        ok = in_set
    elif op == "not_contains":
        ok = not in_set
    else:
        return failed(
            rule,
            actual_value=actual,
            message=f"枚举审核仅支持「包含/不包含」，当前运算符: {op}",
            dimension_type_id=dimension_type_id,
        )

    labels = rule.get("valueLabels") or allowed
    target_text = "、".join(str(x) for x in labels)
    msg = format_requirement_message(
        item_label=item_label,
        op_label=op_label,
        expected=target_text,
        actual=actual_str,
        ok=ok,
    )
    return (passed if ok else failed)(
        rule,
        actual_value=actual,
        message=msg,
        dimension_type_id=dimension_type_id,
    )
