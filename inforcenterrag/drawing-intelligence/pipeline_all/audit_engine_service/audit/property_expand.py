# -*- coding: utf-8 -*-
"""「全部属性」运行时展开（property=__all__）。"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Dict, List, Optional

from .text_resolver import TABLE_AREAS, get_area_items, _is_meta_key

ALL_PROPERTIES = "__all__"

_AREA_LABELS = {
    "title_block": "标题栏",
    "bom": "明细栏",
    "revisions": "变更栏",
}


def is_all_properties(property_name: Any) -> bool:
    return str(property_name or "") == ALL_PROPERTIES


def _fields_from_library(field_library: Optional[Dict[str, Any]], review_area: str) -> List[str]:
    if not field_library:
        return []
    raw = field_library.get("fields")
    if not isinstance(raw, dict):
        raw = field_library
    if not isinstance(raw, dict):
        return []
    names = raw.get(review_area) or []
    if not isinstance(names, list):
        return []
    out: List[str] = []
    seen = set()
    for name in names:
        s = str(name or "").strip()
        if not s or s in seen:
            continue
        seen.add(s)
        out.append(s)
    return out


def resolve_library_properties(
    field_library: Optional[Dict[str, Any]],
    review_area: str,
) -> List[str]:
    """存在性检查：对照审核时字段库。"""
    return _fields_from_library(field_library, review_area)


def resolve_drawing_properties(text_areas: Dict[str, Any], review_area: str) -> List[str]:
    """内容/格式检查：对照本图解析结果中出现的字段。"""
    if review_area == "title_block":
        out: List[str] = []
        seen = set()
        for row in get_area_items(text_areas, "title_block"):
            if not isinstance(row, dict):
                continue
            label = str(row.get("label") or "").strip()
            if label and label not in seen:
                seen.add(label)
                out.append(label)
        return out

    if review_area in TABLE_AREAS:
        out = []
        seen = set()
        for row in get_area_items(text_areas, review_area):
            if not isinstance(row, dict):
                continue
            for key in row:
                k = str(key)
                if _is_meta_key(k) or k in seen:
                    continue
                seen.add(k)
                out.append(k)
        return out

    return []


def _property_label(review_area: str, prop: str) -> str:
    area = _AREA_LABELS.get(review_area, review_area)
    return f"{area} - {prop}"


def expand_rule_by_properties(
    rule: Dict[str, Any],
    properties: List[str],
) -> List[Dict[str, Any]]:
    if not properties:
        return []
    review_area = str(rule.get("review_area") or "")
    expanded: List[Dict[str, Any]] = []
    for prop in properties:
        sub = deepcopy(rule)
        sub["property"] = prop
        label = _property_label(review_area, prop)
        sub["property_label"] = label
        if str(sub.get("existence_target") or "") == "field_required":
            sub["target_label"] = label
        expanded.append(sub)
    return expanded
