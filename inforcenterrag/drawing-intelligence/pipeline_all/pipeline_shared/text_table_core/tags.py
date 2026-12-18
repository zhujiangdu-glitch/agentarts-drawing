"""table 语义标签常量与规范化（PDF/DWG 共用）。"""

from __future__ import annotations

import re
from typing import Any, List, Tuple

TAG_TITLE = "title_block"
TAG_BOM = "bom"
TAG_BOM_HEADER_ONLY = "bom_header_only"
TAG_BOM_BODY_ONLY = "bom_body_only"
TAG_REVISIONS = "revisions"
# 历史细标签：读路径 normalize 映射为 revisions（不强制改盘）
TAG_REVISIONS_HEADER_ONLY = "revisions_header_only"
TAG_ADDITIONAL = "additional_block"
TAG_OTHER = "other"
TAG_TECH = "technical_requirements"

TABLE_CONTENT_TAGS = (TAG_TITLE, TAG_BOM, TAG_REVISIONS, TAG_ADDITIONAL)

TABLE_FINE_TAGS = (
    TAG_TITLE,
    TAG_REVISIONS,
    TAG_BOM,
    TAG_BOM_BODY_ONLY,
    TAG_ADDITIONAL,
    TAG_OTHER,
)

TABLE_EXTRACT_TAGS = (
    TAG_TITLE,
    TAG_REVISIONS,
    TAG_BOM,
    TAG_BOM_BODY_ONLY,
    TAG_ADDITIONAL,
)

TAGS_NEED_DUAL_PANEL = frozenset({TAG_REVISIONS, TAG_BOM, TAG_BOM_BODY_ONLY})

_BOM_GROUP = (TAG_BOM, TAG_BOM_BODY_ONLY)

EXTRACT_PASS_ORDER = (
    (TAG_REVISIONS, (TAG_REVISIONS, TAG_REVISIONS_HEADER_ONLY)),
    (TAG_BOM, (TAG_BOM, TAG_BOM_BODY_ONLY, TAG_BOM_HEADER_ONLY)),
    (TAG_TITLE, (TAG_TITLE,)),
    (TAG_ADDITIONAL, (TAG_ADDITIONAL,)),
)

_TAG_ALIASES = {
    "title": TAG_TITLE,
    "title_block": TAG_TITLE,
    "标题栏": TAG_TITLE,
    "bom": TAG_BOM,
    "明细栏": TAG_BOM,
    "明细表": TAG_BOM,
    "parts_list": TAG_BOM,
    "bom_header_only": TAG_BOM,
    "明细仅表头": TAG_BOM,
    "仅明细表头": TAG_BOM,
    "bom_body_only": TAG_BOM_BODY_ONLY,
    "明细续列": TAG_BOM_BODY_ONLY,
    "明细仅表体": TAG_BOM_BODY_ONLY,
    "revision": TAG_REVISIONS,
    "revisions": TAG_REVISIONS,
    "变更栏": TAG_REVISIONS,
    "变更区": TAG_REVISIONS,
    # 废弃细标：变更仅表头 → 变更栏（与 bom_header_only → bom 同先例）
    "revisions_header_only": TAG_REVISIONS,
    "变更栏仅表头": TAG_REVISIONS,
    "仅变更表头": TAG_REVISIONS,
    "变更仅表头": TAG_REVISIONS,
    "additional_block": TAG_ADDITIONAL,
    "additional": TAG_ADDITIONAL,
    "peripheral": TAG_ADDITIONAL,
    "附加栏": TAG_ADDITIONAL,
    "other": TAG_OTHER,
    "杂质": TAG_OTHER,
    "无关": TAG_OTHER,
    "unknown": TAG_OTHER,
    "technical_requirements": TAG_TECH,
    "技术要求": TAG_TECH,
}


def _collapse_mutex_group(tags: List[str], group: Tuple[str, ...]) -> List[str]:
    present = [t for t in group if t in tags]
    if len(present) <= 1:
        return tags
    keep = present[0]
    drop = set(group) - {keep}
    return [t for t in tags if t not in drop]


def normalize_table_tags(raw: Any) -> List[str]:
    """规范化 VLM 打标 → 细化 tags。"""
    candidates: List[Any] = []
    if isinstance(raw, dict):
        for key in ("tags", "labels", "contents", "regions", "类型"):
            if key in raw:
                val = raw.get(key)
                candidates = val if isinstance(val, list) else [val]
                break
        else:
            for k, v in raw.items():
                if v in (True, 1, "1", "true", "yes", "是"):
                    candidates.append(k)
                elif isinstance(v, str) and v.strip():
                    candidates.append(k)
    elif isinstance(raw, list):
        candidates = raw
    elif isinstance(raw, str):
        candidates = re.split(r"[,，;；|\s]+", raw)

    ordered: List[str] = []
    for item in candidates:
        raw_s = str(item or "").strip()
        if not raw_s:
            continue
        mapped = _TAG_ALIASES.get(raw_s.lower()) or _TAG_ALIASES.get(raw_s)
        if not mapped:
            continue
        if mapped not in ordered:
            ordered.append(mapped)

    ordered = _collapse_mutex_group(ordered, _BOM_GROUP)

    classic = [t for t in ordered if t in TABLE_EXTRACT_TAGS and t != TAG_ADDITIONAL]
    if classic:
        return classic
    if TAG_ADDITIONAL in ordered:
        return [TAG_ADDITIONAL]
    if TAG_OTHER in ordered:
        return [TAG_OTHER]
    return [TAG_OTHER]


def coarse_tags_for_result(tags: List[str]) -> List[str]:
    out: List[str] = []
    for t in tags or []:
        if t == TAG_TITLE and TAG_TITLE not in out:
            out.append(TAG_TITLE)
        elif t in (TAG_BOM, TAG_BOM_HEADER_ONLY, TAG_BOM_BODY_ONLY) and TAG_BOM not in out:
            out.append(TAG_BOM)
        elif t in (TAG_REVISIONS, TAG_REVISIONS_HEADER_ONLY) and TAG_REVISIONS not in out:
            out.append(TAG_REVISIONS)
        elif t == TAG_ADDITIONAL and TAG_ADDITIONAL not in out:
            out.append(TAG_ADDITIONAL)
    return out


def extract_passes_for_tags(tags: List[str]) -> List[str]:
    passes: List[str] = []
    for coarse, group in EXTRACT_PASS_ORDER:
        if any(t in (tags or []) for t in group):
            passes.append(coarse)
    return passes


def tags_need_dual_panel(tags: List[str]) -> bool:
    return any(t in TAGS_NEED_DUAL_PANEL for t in (tags or []))


def table_tags_need_extract(tags: List[str]) -> bool:
    return any(t in TABLE_EXTRACT_TAGS for t in (tags or []))
