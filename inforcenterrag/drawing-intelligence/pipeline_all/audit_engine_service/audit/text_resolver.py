# -*- coding: utf-8 -*-
"""从 native text_areas JSON 解析字段值。"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

TABLE_AREAS = frozenset({"bom", "revisions"})
META_PREFIX = "_"
META_KEYS = frozenset(
    {
        "is_inferred",
        "is_header_inferred",
        "box_page_norm",
        "bbox",
        "ocr_line_indices",
        "_source_crop",
    }
)


def _is_meta_key(key: str) -> bool:
    k = str(key)
    if k in META_KEYS:
        return True
    if k.startswith(META_PREFIX):
        return True
    if k.endswith("_box_page_norm") or k.endswith("_ocr_line_indices"):
        return True
    return False


def get_area_items(text_areas: Dict[str, Any], area: str) -> List[Any]:
    raw = (text_areas or {}).get(area)
    if isinstance(raw, list):
        return raw
    return []


def normalize_property_key(name: Any) -> str:
    """标题栏/表格字段名归一化：去空白、去尾部标点，便于规则「图号」匹配提取「图 号」。"""
    s = str(name or "").strip()
    s = re.sub(r"[:：\.．,，;；]+$", "", s)
    return re.sub(r"\s+", "", s)


def _title_block_label_matches(row_label: Any, property_name: str) -> bool:
    if str(row_label or "") == property_name:
        return True
    return normalize_property_key(row_label) == normalize_property_key(property_name)


def _find_title_block_row(
    text_areas: Dict[str, Any], property_name: str
) -> Optional[Dict[str, Any]]:
    for row in get_area_items(text_areas, "title_block"):
        if isinstance(row, dict) and _title_block_label_matches(row.get("label"), property_name):
            return row
    return None


def resolve_title_block_value(text_areas: Dict[str, Any], property_name: str) -> Tuple[Optional[Any], bool]:
    """返回 (value, found)。"""
    row = _find_title_block_row(text_areas, property_name)
    if row is not None:
        return row.get("value"), True
    return None, False


def resolve_table_column_values(
    text_areas: Dict[str, Any],
    area: str,
    property_name: str,
) -> List[Any]:
    values: List[Any] = []
    for row in get_area_items(text_areas, area):
        if not isinstance(row, dict):
            continue
        if property_name in row and not _is_meta_key(property_name):
            values.append(row.get(property_name))
    return values


def resolve_text_field(
    text_areas: Dict[str, Any],
    review_area: str,
    property_name: str,
) -> Tuple[Optional[Any], bool]:
    """
    标题栏：单值 + found。
    表格区：返回首行值；found 表示至少有一行含该列。
    """
    if review_area == "title_block":
        return resolve_title_block_value(text_areas, property_name)
    if review_area in TABLE_AREAS:
        values = resolve_table_column_values(text_areas, review_area, property_name)
        if not values:
            return None, False
        return values[0], True
    return None, False


def resolve_text_field_rows(
    text_areas: Dict[str, Any],
    review_area: str,
    property_name: str,
) -> List[Tuple[int, Any]]:
    """表格区返回 (row_index, value) 列表；标题栏仅 0 或 1 条。"""
    if review_area == "title_block":
        value, found = resolve_title_block_value(text_areas, property_name)
        return [(0, value)] if found else []

    out: List[Tuple[int, Any]] = []
    for idx, row in enumerate(get_area_items(text_areas, review_area)):
        if not isinstance(row, dict):
            continue
        if property_name in row and not _is_meta_key(property_name):
            out.append((idx, row.get(property_name)))
    return out


def iter_table_field_rows(
    text_areas: Dict[str, Any],
    area: str,
    property_name: str,
) -> List[Tuple[int, Any, bool]]:
    """
    表格区每一数据行：(row_index, value, has_column)。
    has_column=False 表示该行无该列字段。
    """
    out: List[Tuple[int, Any, bool]] = []
    for idx, row in enumerate(get_area_items(text_areas, area)):
        if not isinstance(row, dict):
            continue
        has_col = property_name in row and not _is_meta_key(property_name)
        out.append((idx, row.get(property_name) if has_col else None, has_col))
    return out


def area_exists(text_areas: Dict[str, Any], review_area: str) -> bool:
    """
    区域是否存在（版式层）。
    - 标题栏：有字段结构即存在（字段值可为空）
    - 明细栏/变更栏：有数据行即存在；空列表暂视为未检出该区域
      （样本暂无「空表但区域存在」的独立标记）
    """
    raw = (text_areas or {}).get(review_area)
    if raw is None:
        return False
    if not isinstance(raw, list):
        return False
    if review_area == "title_block":
        return any(isinstance(r, dict) and str(r.get("label") or "").strip() for r in raw)
    return len(raw) > 0


def area_has_content(text_areas: Dict[str, Any], review_area: str) -> bool:
    """兼容旧名：语义改为区域存在，不再要求「有非空内容」。"""
    return area_exists(text_areas, review_area)


def _build_style_dict(row: Dict[str, Any], *, property_name: str = "") -> Optional[Dict[str, Any]]:
    """从提取侧扁平字段构建审核用 style 字典（font / font_size / color）。"""
    if isinstance(row.get("style"), dict):
        style = dict(row["style"])
    else:
        style = {}

    def _merge(prefix: str = "") -> None:
        font_key = f"{prefix}font" if prefix else "font"
        size_key = f"{prefix}font_size" if prefix else "font_size"
        color_key = f"{prefix}font_color" if prefix else "font_color"
        if row.get(font_key) is not None:
            style["font"] = row[font_key]
        if row.get(size_key) is not None:
            style["font_size"] = row[size_key]
        color_val = row.get(color_key)
        if color_val is not None:
            style["color"] = color_val

    # 标题栏：格式审核默认取 value 侧样式（与 property 对应字段值一致）
    if row.get("value_font") is not None or row.get("value_font_size") is not None or row.get("value_font_color") is not None:
        _merge("value_")
    elif row.get("label_font") is not None or row.get("label_font_size") is not None or row.get("label_font_color") is not None:
        _merge("label_")
    else:
        _merge("")

    fonts = row.get("_fonts")
    if property_name and isinstance(fonts, dict):
        col = fonts.get(property_name)
        if isinstance(col, dict):
            if col.get("font") is not None:
                style["font"] = col["font"]
            if col.get("font_size") is not None:
                style["font_size"] = col["font_size"]
            if col.get("font_color") is not None:
                style["color"] = col["font_color"]

    if style.get("color") is None and row.get("font_color") is not None:
        style["color"] = row["font_color"]

    return style if style else None


def resolve_row_style(
    text_areas: Dict[str, Any],
    review_area: str,
    property_name: str,
    row_index: int = 0,
) -> Optional[Dict[str, Any]]:
    if review_area == "title_block":
        row = _find_title_block_row(text_areas, property_name)
        if row is not None:
            return _build_style_dict(row, property_name=property_name)
        return None

    items = get_area_items(text_areas, review_area)
    if 0 <= row_index < len(items) and isinstance(items[row_index], dict):
        return _build_style_dict(items[row_index], property_name=property_name)
    return None
