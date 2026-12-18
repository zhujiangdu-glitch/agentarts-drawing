# -*- coding: utf-8 -*-
"""文本字符类型分类（供格式审核）。"""

from __future__ import annotations

import re
from typing import FrozenSet, Iterable, Set

_DATE_PATTERNS = (
    re.compile(r"^\d{4}[-/年]\d{1,2}[-/月]\d{1,2}"),
    re.compile(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}"),
    re.compile(r"^\d{1,2}[-/]\d{1,2}[-/]\d{4}"),
)

_CHAR_CLASSIFIERS = {
    "chinese": re.compile(r"[\u4e00-\u9fff]"),
    "uppercase": re.compile(r"[A-Z]"),
    "lowercase": re.compile(r"[a-z]"),
    "digit": re.compile(r"[0-9]"),
    "special": re.compile(r"[^\w\u4e00-\u9fff]"),
}


def _looks_like_date(text: str) -> bool:
    s = text.strip()
    if not s:
        return False
    return any(p.search(s) for p in _DATE_PATTERNS)


def classify_char_types(text: str) -> Set[str]:
    """返回文本中出现的字符类型集合。"""
    if text is None:
        return set()
    s = str(text)
    if not s.strip():
        return set()

    found: Set[str] = set()
    for name, pattern in _CHAR_CLASSIFIERS.items():
        if pattern.search(s):
            found.add(name)
    if _looks_like_date(s):
        found.add("date")
    return found


def segment_matches(text: str, *, length: int, char_type: str) -> bool:
    """判断分段是否满足长度与字符类型约束。"""
    if length <= 0:
        return False
    if len(text) != length:
        return False
    if not char_type:
        return True
    if char_type == "date":
        return _looks_like_date(text)
    types = classify_char_types(text)
    if char_type == "special":
        return bool(types.intersection({"special"}))
    return char_type in types


def split_by_separator(text: str, separator: str) -> list[str]:
    if separator == "":
        return list(text)
    return text.split(separator)
