# -*- coding: utf-8 -*-
"""OCR/CAD 文本样式字段归一化，供格式审核与提取结果对齐。"""

from __future__ import annotations

import re
from typing import Any, Optional

from .text_operators import apply_text_operator


_FONT_SIZE_EPS = 0.05
_HEX6_RE = re.compile(r"^#?[0-9a-fA-F]{6}$")
_RGB_RE = re.compile(
    r"^\s*r\s*=\s*(\d+)\s*,\s*g\s*=\s*(\d+)\s*,\s*b\s*=\s*(\d+)\s*$",
    flags=re.IGNORECASE,
)

# 旧规则若仍存颜色名，审核时映射为 hex 再比
_LEGACY_NAMED_HEX = {
    "black": "#000000",
    "white": "#ffffff",
    "red": "#ff0000",
    "blue": "#0000ff",
    "green": "#008000",
    "yellow": "#ffff00",
}


def _to_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def normalize_font(value: Any) -> str:
    """字体名归一化：去扩展名，保留用户录入名称（不做 slug 别名映射）。"""
    s = str(value or "").strip()
    if not s:
        return ""
    if isinstance(value, dict):
        s = str(value.get("family") or value.get("name") or "").strip()
    lower = s.lower()
    for ext in (".ttc", ".ttf", ".otf", ".shx"):
        if lower.endswith(ext):
            return s[: -len(ext)].strip()
    return s.strip()


def _parse_rgb_string(value: str) -> Optional[tuple[int, int, int]]:
    m = _RGB_RE.match(value)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def _rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{r:02x}{g:02x}{b:02x}"


def normalize_color(value: Any) -> str:
    """颜色归一化为小写 #rrggbb；PRT 的 r=,g=,b= 与 DWG 的 #hex 互通。"""
    s = str(value or "").strip()
    if not s:
        return ""

    lower = s.lower()
    if lower in _LEGACY_NAMED_HEX:
        return _LEGACY_NAMED_HEX[lower]

    rgb = _parse_rgb_string(lower)
    if rgb is not None:
        return _rgb_to_hex(*rgb)

    if lower.startswith("#") and _HEX6_RE.match(lower):
        return lower

    if _HEX6_RE.match(lower):
        return f"#{lower}"

    return lower


def normalize_font_size(value: Any) -> Optional[float]:
    return _to_float(value)


def compare_font_size(actual: Any, expected: Any, op_id: str) -> bool:
    a = normalize_font_size(actual)
    e = normalize_font_size(expected)
    if a is None or e is None:
        return apply_text_operator(actual, op_id, expected)
    if op_id == "eq":
        return abs(a - e) <= _FONT_SIZE_EPS
    if op_id == "ne":
        return abs(a - e) > _FONT_SIZE_EPS
    return apply_text_operator(a, op_id, e)


def compare_font(actual: Any, expected: Any, op_id: str) -> bool:
    a = normalize_font(actual)
    e = normalize_font(expected)
    if not a or not e:
        return apply_text_operator(actual, op_id, expected)
    if op_id == "eq":
        return a.casefold() == e.casefold()
    if op_id == "ne":
        return a.casefold() != e.casefold()
    return apply_text_operator(a, op_id, e)


def compare_color(actual: Any, expected: Any, op_id: str) -> bool:
    a = normalize_color(actual)
    e = normalize_color(expected)
    if not a or not e:
        return apply_text_operator(actual, op_id, expected)
    if op_id == "eq":
        return a == e
    if op_id == "ne":
        return a != e
    return apply_text_operator(a, op_id, e)


def compare_style_attribute(attribute: str, actual: Any, expected: Any, op_id: str) -> bool:
    """按属性类型比较样式值。"""
    attr = str(attribute or "").strip()
    if attr == "font_size":
        return compare_font_size(actual, expected, op_id)
    if attr == "font":
        return compare_font(actual, expected, op_id)
    if attr == "color":
        return compare_color(actual, expected, op_id)
    return apply_text_operator(actual, op_id, expected)
