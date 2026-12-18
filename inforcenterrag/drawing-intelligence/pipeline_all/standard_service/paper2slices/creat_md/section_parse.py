from __future__ import annotations

import re
from dataclasses import dataclass

# 4.2 / 4.2.1 / 1
_NUMERIC_RE = re.compile(
    r"^\s*(\d+(?:\.\d+)*)\s*[-–—]?\s*(.*)\s*$",
    re.UNICODE,
)
_APPENDIX_RE = re.compile(
    r"^\s*附录\s*([A-Za-z0-9一二三四五六七八九十]+)\s*(.*)\s*$",
    re.UNICODE,
)
# 标题行开头的编号段（仅数字、点、空格）
_SECTION_PREFIX_RE = re.compile(r"^[\d.\s]+")


@dataclass
class SectionInfo:
    section_key: str | None
    section_depth: int
    title_only: str
    parse_method: str  # numeric | appendix | plain | failed


def normalize_title_ocr_text(text: str) -> str:
    """
    修复 OCR 在章节编号里插入的空格，如「4. 2 4」「4 1」→「4.2.4」「4.1」。
    只处理开头编号段，不改动中文标题。
    """
    text = (text or "").strip()
    if not text:
        return text
    m = _SECTION_PREFIX_RE.match(text)
    if not m:
        return text
    prefix, tail = m.group(0), text[m.end() :]
    if not re.search(r"\d", prefix):
        return text
    p = re.sub(r"\s*\.\s*", ".", prefix)
    p = re.sub(r"\.{2,}", ".", p)
    while re.search(r"(?<=\d)\s+(?=\d)", p):
        p = re.sub(r"(?<=\d)\s+(?=\d)", ".", p, count=1)
    p = p.strip(". ")
    if not p:
        return text
    if tail:
        return f"{p} {tail.lstrip()}"
    return p


def title_ocr_needs_vlm(text: str) -> bool:
    """编号仍可疑时走 VLM（即使 OCR 置信度较高）。"""
    orig = (text or "").strip()
    if not orig:
        return False
    normed = normalize_title_ocr_text(orig)
    if normed != orig:
        info = parse_section_title(normed)
        if info.parse_method == "numeric" and not (info.title_only or "").lstrip().startswith("."):
            return False
        if info.parse_method in ("numeric", "appendix"):
            return False
    t = normed

    # 仅匹配「点号两侧有空格」的 OCR 噪声，避免误伤正常「4.2.4」
    if re.search(r"^\d+(?:\s+\.\s*|\.\s+)\d", t):
        return True
    if re.match(r"^\d+(?:\s+\d+){2,}", t):
        return True
    if re.match(r"^\d+\s+\d+\s+\S", t) and "." not in t.split(maxsplit=2)[0]:
        return True
    info = parse_section_title(t)
    if info.parse_method == "numeric" and (info.title_only or "").lstrip().startswith("."):
        return True
    if re.search(r"[\u4e00-\u9fff]\S*\s+\d+\.?\s*$", t):
        return True
    lead = re.match(r"^((?:\d+[.\s]*)+)", t)
    if lead and info.section_key:
        digit_parts = re.findall(r"\d+", lead.group(1))
        if len(digit_parts) > len(info.section_key.split(".")):
            return True
    return False


def section_depth_from_key(key: str) -> int:
    if key.startswith("附录"):
        rest = key[2:]
        if rest and re.match(r"^\d", rest):
            return 1 + len(rest.split("."))
        return 1
    if "." in key:
        return len(key.split("."))
    return 1


def parse_section_title(raw_text: str) -> SectionInfo:
    text = normalize_title_ocr_text((raw_text or "").strip())
    if not text:
        return SectionInfo(None, 1, "", "failed")

    m = _NUMERIC_RE.match(text)
    if m:
        key = m.group(1)
        tail = (m.group(2) or "").strip()
        return SectionInfo(
            key,
            section_depth_from_key(key),
            tail or text,
            "numeric",
        )

    m = _APPENDIX_RE.match(text)
    if m:
        key = f"附录{m.group(1)}"
        tail = (m.group(2) or "").strip()
        return SectionInfo(key, section_depth_from_key(key), tail or text, "appendix")

    return SectionInfo(None, 1, text, "plain")


def is_child_section_key(parent: str | None, child: str | None) -> bool:
    """child 是否为 parent 的下级编号（如 4.2 → 4.2.1）。"""
    if not parent or not child or child == parent:
        return False
    return child.startswith(parent + ".")
