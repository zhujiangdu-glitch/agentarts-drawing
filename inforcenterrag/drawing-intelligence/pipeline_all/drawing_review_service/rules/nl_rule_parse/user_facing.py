# -*- coding: utf-8 -*-
"""自然语言预检/解析 — 面向用户的文案（中文标签）。"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence

# LLM / validate 内部 missing 键 → 界面展示
MISSING_KEY_LABELS_ZH: Dict[str, str] = {
    "property": "字段名",
    "operator": "运算符",
    "value": "条件值",
    "attribute": "格式属性",
    "existence_target": "存在性范围",
    "condition_kind": "规则类型",
    "segments": "分段格式",
    "separator": "段间连接符",
    "param_id": "审核参数",
    "audit_item_id": "二级审核项",
    "dimensionType": "尺寸类别",
    "dimension_type_id": "尺寸类别",
}


def missing_keys_to_labels_zh(keys: Sequence[str]) -> List[str]:
    out: List[str] = []
    for k in keys or []:
        key = str(k or "").strip()
        if not key:
            continue
        label = MISSING_KEY_LABELS_ZH.get(key, key)
        if label not in out:
            out.append(label)
    return out


def attach_missing_labels_zh(payload: Dict[str, Any]) -> Dict[str, Any]:
    """为 API 响应补充 missing_labels_zh（保留原 missing 供程序使用）。"""
    missing = payload.get("missing")
    if isinstance(missing, list) and missing:
        payload["missing_labels_zh"] = missing_keys_to_labels_zh(missing)
    return payload


# LLM reason 中常见英文/内部键（面向用户文案需剔除）
_REASON_FORBIDDEN_EN = re.compile(
    r"\b("
    r"schema|float|int|bool|string|array|null|enum|"
    r"eq|ne|gt|gte|lt|lte|contains|not_contains|"
    r"param_id|audit_item_id|parse_mode|operator|missing|slots|"
    r"dimension_type_id|dimensionType|audit_item|subtype_enum|enum_context|simple"
    r")\b",
    re.IGNORECASE,
)
_REASON_ASCII_WORD = re.compile(r"[a-zA-Z_]{3,}")


def sanitize_llm_reason_zh(reason: str) -> str:
    """若 reason 含英文技术词则视为不可展示，返回空串以便用结构化摘要兜底。"""
    text = str(reason or "").strip()
    if not text:
        return ""
    if _REASON_FORBIDDEN_EN.search(text):
        return ""
    if _REASON_ASCII_WORD.search(text):
        return ""
    return text


def format_drawing_condition_summary_zh(
    dim_type: Dict[str, Any],
    condition: Optional[Dict[str, Any]],
) -> str:
    """由已组装的 condition 生成一句中文解析说明。"""
    if not condition:
        return ""
    dim_label = str(dim_type.get("label_zh") or "绘图区").strip()
    ann = condition.get("annotationType")
    if isinstance(ann, dict) and ann.get("label_zh"):
        scope = f"{dim_label}（{ann.get('label_zh')}）"
    else:
        scope = dim_label

    audit = condition.get("auditItem") if isinstance(condition.get("auditItem"), dict) else {}
    item_label = str(audit.get("label_zh") or "").strip()

    op = condition.get("operator") if isinstance(condition.get("operator"), dict) else {}
    op_label = str(op.get("label_zh") or "").strip()

    val_labels = condition.get("valueLabels")
    if isinstance(val_labels, list) and val_labels:
        val_text = "、".join(str(x) for x in val_labels if x is not None and str(x).strip())
    elif condition.get("value") is not None and condition.get("value") != "":
        val_text = str(condition.get("value"))
    else:
        val_text = ""

    if item_label and op_label and val_text:
        return f"已解析：{scope} · {item_label} {op_label} {val_text}"
    if item_label and op_label:
        return f"已解析：{scope} · {item_label} {op_label}"
    if item_label:
        return f"已解析：{scope} · {item_label}"
    return f"已解析：{scope}"


def finalize_drawing_parse_reason(
    llm_reason: str,
    *,
    status: str,
    condition: Optional[Dict[str, Any]],
    dim_type: Dict[str, Any],
    missing: Sequence[str],
) -> str:
    """解析 API 面向用户的 reason：优先结构化摘要，避免透传 LLM 英文说明。"""
    st = str(status or "none").lower()
    summary = format_drawing_condition_summary_zh(dim_type, condition)
    missing_zh = missing_keys_to_labels_zh(missing)

    if st == "full":
        return summary or "已成功解析为结构化绘图区规则"

    if st == "partial":
        base = summary or sanitize_llm_reason_zh(llm_reason) or "已部分识别结构化条件"
        if missing_zh:
            return f"{base}；待补全：{'、'.join(missing_zh)}"
        return base or "已部分解析，请补全结构化字段"

    cleaned = sanitize_llm_reason_zh(llm_reason)
    if cleaned:
        return cleaned
    if missing_zh:
        return f"无法完整解析；待补全：{'、'.join(missing_zh)}"
    return "无法解析为绘图区结构化规则，请保留为自然语言规则"
