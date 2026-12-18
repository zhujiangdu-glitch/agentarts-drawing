# -*- coding: utf-8 -*-
"""分类用文本归一化与尾注剥离（自 dimension_models.parse_utils 精简迁入）。"""

from __future__ import annotations

import re

_RE_WS = re.compile(r"\s+")
RE_REFERENCE_WHOLE = re.compile(r"^\(\s*[\d.]+\s*\)$")
RE_TRAILING_NOTE_SUFFIX = re.compile(
    r"^(?P<core>.+?)\s*\(\s*(?P<note>[^)]+)\s*\)\s*$"
)
RE_TRAILING_NOTE_NUMERIC_ONLY = re.compile(r"^[\d.\s]+$")
RE_TRAILING_PAREN_TOLERANCE = re.compile(
    r"^(?:"
    r"±\s*\d+(?:\.\d+)?"
    r"|"
    r"[+\−\-]\s*\d+(?:\.\d+)?(?:\s*/\s*[+\−\-]?\s*\d+(?:\.\d+)?)?"
    r"|"
    r"(?:H|h|JS|js|K|k|N|n|P|p|R|r|S|s|U|u|V|v|Y|y|Z|z)\d{1,2}"
    r"(?:\s*/\s*(?:H|h|JS|js|K|k|N|n|P|p|R|r|S|s|U|u|V|v|Y|y|Z|z)\d{1,2})?"
    r")$",
    re.IGNORECASE,
)


def normalize_latex_diameter_symbol(text: str) -> str:
    """VLM 后处理：LaTeX 直径命令 \\Phi → Unicode Φ（保留空白与换行）。"""
    if not text:
        return text
    return text.replace("\\Phi", "Φ")


def normalize_text(text: str) -> str:
    """统一括号、直径符号并压缩空白。"""
    s = (text or "").strip()
    s = s.replace("（", "(").replace("）", ")")
    s = normalize_latex_diameter_symbol(s)
    for old in ("∅", "⌀", "φ"):
        s = s.replace(old, "Φ")
    return _RE_WS.sub(" ", s)


def split_trailing_note(text: str) -> tuple[str, str]:
    """拆分尾部括号附注，返回 (主体, trailing_note)。"""
    s = normalize_text(text)
    if not s:
        return "", ""
    if RE_REFERENCE_WHOLE.match(s):
        return s, ""
    m = RE_TRAILING_NOTE_SUFFIX.match(s)
    if not m:
        return s, ""
    note = m.group("note").strip()
    if not note or RE_TRAILING_NOTE_NUMERIC_ONLY.match(note):
        return s, ""
    if RE_TRAILING_PAREN_TOLERANCE.match(note):
        return s, ""
    core = m.group("core").strip()
    if not core:
        return s, ""
    return core, note


def peel_trailing_note_for_match(text: str) -> str:
    """分类匹配用：去掉尾部括号附注后的主体文本。"""
    core, _ = split_trailing_note(text)
    return core
