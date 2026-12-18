"""结构化审核条件序列化。"""

from __future__ import annotations

from typing import Any, Dict, List

AREA_LABELS = {
    "title_block": "标题栏",
    "bom": "明细表",
    "revisions": "变更栏",
    "technical_requirements": "技术要求",
    "drawing_area": "绘图区",
}

OPERATOR_LABELS = {
    "eq": "等于",
    "neq": "不等于",
    "contains": "包含",
    "not_contains": "不包含",
    "empty": "为空",
    "not_empty": "不为空",
    "char_type_includes": "字符类型包括",
    "char_type_excludes": "字符类型不包括",
    "gt": "大于",
    "gte": "大于或等于",
    "lt": "小于",
    "lte": "小于或等于",
}


def _target_label(target_id: str) -> str:
    if not target_id:
        return ""
    try:
        from drawing_review_service.models.annotation_targets import annotation_target_label

        return annotation_target_label(target_id) or target_id
    except Exception:
        return target_id


def format_single_condition(c: Dict[str, Any], index: int) -> str:
    schema_version = c.get("schema_version")
    natural_language = str(c.get("natural_language") or "").strip()
    if schema_version == 2 or natural_language or c.get("dimensionType"):
        if natural_language:
            return f"{index}. {natural_language}"
        dim = c.get("dimensionType") or {}
        dim_label = dim.get("label_zh") or dim.get("id") or ""
        audit = c.get("auditItem") or {}
        audit_label = audit.get("label_zh") or audit.get("id") or ""
        op = c.get("operator") or {}
        op_label = op.get("label_zh") or OPERATOR_LABELS.get(str(op.get("id") or ""), "")
        value = c.get("value")
        value_part = ""
        if value is not None and value != "":
            if isinstance(value, list):
                labels = c.get("valueLabels") or value
                value_part = "、".join(str(x) for x in labels)
            else:
                value_part = str(value)
        parts = [p for p in [dim_label, audit_label, op_label, value_part] if p]
        if parts:
            return f"{index}. 绘图区 · " + " · ".join(parts)

    area = str(c.get("area") or "")
    if isinstance(area, dict):
        area = str(area.get("id") or "")
    area_label = AREA_LABELS.get(area, area)
    op = OPERATOR_LABELS.get(str(c.get("operator") or ""), str(c.get("operator") or ""))
    value = str(c.get("value") or "").strip()
    value_part = f"「{value}」" if value else ""

    if area == "technical_requirements":
        return f"{index}. {area_label} · {op}{value_part}"

    if area == "drawing_area":
        target = _target_label(str(c.get("property") or ""))
        param = str(c.get("param_desc") or "").strip()
        param_part = f" · 参数「{param}」" if param else ""
        return f"{index}. {area_label} · {target}{param_part} · {op}{value_part}"

    prop = str(c.get("property") or "").strip() or "（未指定字段）"
    return f"{index}. {area_label} · {prop} · {op}{value_part}"


def format_audit_conditions(conditions: List[Dict[str, Any]]) -> str:
    if not conditions:
        return ""
    lines = [format_single_condition(c, i) for i, c in enumerate(conditions, 1)]
    return "【结构化审核条件】\n" + "\n".join(lines)


def effective_audit_prompt(free_text: str, conditions: List[Dict[str, Any]]) -> str:
    parts: List[str] = []
    text = (free_text or "").strip()
    if text:
        parts.append(text)
    cond = format_audit_conditions(conditions or [])
    if cond:
        parts.append(cond)
    return "\n\n".join(parts)
