# -*- coding: utf-8 -*-
"""绘图区 schema 辅助：尺寸类别目录（供预检 / 解析 prompt 使用）。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional


def _has_enum_value_context(parameters: List[Dict[str, Any]]) -> bool:
    for param in parameters:
        if param.get("kind") == "enum_value":
            return True
        for child in param.get("children") or []:
            if child.get("kind") == "field":
                continue
    return any(p.get("kind") == "enum_value" for p in parameters)


def find_subtype_enum_fields(parameters: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """一级 enum field，且存在 enum_value 子入口（用于 subtype_enum 规则）。"""
    level1 = [p for p in parameters if p.get("level") == 1]
    parent_ids = {
        str(p.get("parentField"))
        for p in level1
        if p.get("kind") == "enum_value" and p.get("parentField")
    }
    return [
        p
        for p in level1
        if p.get("kind") == "field" and p.get("type") == "enum" and str(p.get("id") or "") in parent_ids
    ]


def _has_subtype_enum(parameters: List[Dict[str, Any]]) -> bool:
    return bool(find_subtype_enum_fields(parameters))


def build_dimension_type_catalog(dimension_types: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    从 drawing_audit schema 的 dimension_types 构建预检用轻量目录。
    含 editable=false 的项，供预检识别「未开放编辑器」的类型。
    """
    catalog: List[Dict[str, Any]] = []
    for dt in dimension_types or []:
        dt_id = str(dt.get("id") or "").strip()
        if not dt_id:
            continue
        params = list(dt.get("parameters") or [])
        editor_supported = dt.get("rule_editor_supported", True) is not False
        editable = editor_supported and bool(params)
        supports: List[str] = []
        if editable:
            supports.append("simple")
            if _has_subtype_enum(params):
                supports.append("subtype_enum")
            if _has_enum_value_context(params):
                supports.append("enum_context")
            parse_mode = supports[-1] if len(supports) > 1 else "simple"
        else:
            parse_mode = "unsupported"
        entry: Dict[str, Any] = {
            "id": dt_id,
            "label_zh": str(dt.get("label_zh") or dt_id),
            "editable": editable,
            "parse_mode": parse_mode,
        }
        if supports:
            entry["supports_parse_modes"] = supports
        note = str(dt.get("rule_editor_note") or "").strip()
        if note:
            entry["note"] = note
        catalog.append(entry)
    return catalog


def catalog_by_id(catalog: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    return {str(item["id"]): item for item in catalog if item.get("id")}


def find_enum_value_param(
    parameters: List[Dict[str, Any]],
    hint: str,
) -> Optional[Dict[str, Any]]:
    """按 label_zh 或 value 匹配 enum_value 一级参数（如直线度、光孔）。"""
    raw = str(hint or "").strip()
    if not raw:
        return None
    normalized = raw.replace(" ", "")
    matches: List[tuple[int, Dict[str, Any]]] = []
    for param in parameters:
        if param.get("kind") != "enum_value":
            continue
        label = str(param.get("label_zh") or "")
        label_norm = label.replace(" ", "")
        value = str(param.get("value") or "").strip()
        if label_norm and (
            label_norm == normalized or normalized in label_norm or label_norm in normalized
        ):
            matches.append((len(label_norm), param))
            continue
        if value and value == raw:
            matches.append((len(value) + 100, param))
    if not matches:
        return None
    matches.sort(key=lambda x: x[0], reverse=True)
    return matches[0][1]


def resolve_annotation_type_payload(
    dimension_types: List[Dict[str, Any]],
    dimension_type_id: str,
    hint: Any,
) -> Optional[Dict[str, Any]]:
    """将子类型 hint（中文名 / value / 已有 dict）规范为 annotation_type 落库形状。"""
    if isinstance(hint, dict):
        value = str(hint.get("value") or "").strip()
        label = str(hint.get("label_zh") or "").strip()
        if not value and not label:
            return None
        lookup = value or label
    else:
        lookup = str(hint or "").strip()
        if not lookup:
            return None
    dt = next((d for d in dimension_types or [] if d.get("id") == dimension_type_id), None)
    if not dt:
        return None
    param = find_enum_value_param(list(dt.get("parameters") or []), lookup)
    if not param:
        return None
    value = str(param.get("value") or "").strip()
    if not value:
        return None
    return {
        "id": str(param.get("id") or ""),
        "label_zh": str(param.get("label_zh") or value),
        "value": value,
        "parentField": str(param.get("parentField") or ""),
    }


def list_subtype_labels(
    dimension_types: List[Dict[str, Any]],
    dimension_type_id: str,
) -> List[str]:
    """某尺寸类型下全部子类型中文标签（按长度降序，便于正文匹配）。"""
    dt = next((d for d in dimension_types or [] if d.get("id") == dimension_type_id), None)
    if not dt:
        return []
    labels: List[str] = []
    for param in dt.get("parameters") or []:
        if param.get("kind") != "enum_value":
            continue
        label = str(param.get("label_zh") or "").strip()
        if label:
            labels.append(label)
    return sorted(labels, key=len, reverse=True)


def guess_enum_context_hint(
    text: str,
    dimension_types: List[Dict[str, Any]],
    dimension_type_id: str,
) -> str | None:
    """从文本中匹配 enum_value 子类型标签（如直线度、圆跳动、光孔）。"""
    raw = str(text or "")
    if not raw:
        return None
    dt = next((d for d in dimension_types if d.get("id") == dimension_type_id), None)
    if not dt:
        return None
    matches: List[tuple[int, str]] = []
    for param in dt.get("parameters") or []:
        if param.get("kind") != "enum_value":
            continue
        label = str(param.get("label_zh") or "")
        if label and label in raw:
            matches.append((len(label), label))
    if not matches:
        return None
    matches.sort(reverse=True)
    return matches[0][1]


def guess_dimension_type_from_text(
    text: str,
    catalog: List[Dict[str, Any]],
    dimension_types: Optional[List[Dict[str, Any]]] = None,
) -> str | None:
    """LLM 不可用时的关键词兜底：在 editable 类型中匹配 label_zh 或 enum 子类型。"""
    raw = str(text or "")
    if not raw:
        return None
    editable_ids = {str(c["id"]) for c in catalog if c.get("editable")}
    editable = [c for c in catalog if c.get("editable")]
    # 长标签优先，避免「直径」误匹配「球直径」前先匹配更长的 — 按 label 长度降序
    for item in sorted(editable, key=lambda x: len(str(x.get("label_zh") or "")), reverse=True):
        label = str(item.get("label_zh") or "")
        if label and label in raw:
            return str(item["id"])
    if dimension_types:
        matches: List[tuple[int, str]] = []
        for dt in dimension_types:
            dt_id = str(dt.get("id") or "")
            if dt_id not in editable_ids:
                continue
            for param in dt.get("parameters") or []:
                if param.get("kind") != "enum_value":
                    continue
                label = str(param.get("label_zh") or "")
                if label and label in raw:
                    matches.append((len(label), dt_id))
        if matches:
            matches.sort(reverse=True)
            return matches[0][1]
    return None
