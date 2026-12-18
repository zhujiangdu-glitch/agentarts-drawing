"""table 打标后处理（DWG cell 门控；PDF 可逐步对齐）。"""

from __future__ import annotations

import re
from typing import Any, List

from pipeline_shared.text_table_core.tags import (
    TAG_BOM,
    TAG_BOM_BODY_ONLY,
    TAG_REVISIONS,
    TAG_REVISIONS_HEADER_ONLY,
    normalize_table_tags,
)

_REVISION_STRONG = re.compile(
    r"(标记|处数|分区|更改文件号|更改文件|签字|日期|版本|变更|修改)",
    re.I,
)
_BOM_HINT = re.compile(r"(序号|名称|数量|材料|图号|代号|备注|单件|总计)", re.I)
_PIPE_FLANGE = re.compile(r"(管口|法兰|焊缝|接管)", re.I)


def reconcile_tags_with_reason(tags: list[str], reason: str) -> list[str]:
    """理由与 tags 对账：理由承认的语义区须出现在 tags。"""
    out = list(tags or [])
    r = str(reason or "")
    if not r.strip():
        return out
    if re.search(r"明细|bom|零件|序号.*名称", r, re.I) and TAG_BOM not in out and TAG_BOM_BODY_ONLY not in out:
        if "续列" in r or "bom_body" in r.lower():
            out.append(TAG_BOM_BODY_ONLY)
        else:
            out.append(TAG_BOM)
    if re.search(r"变更|revision", r, re.I):
        if TAG_REVISIONS not in out:
            out.append(TAG_REVISIONS)
    return normalize_table_tags(out)


def _cell_text_clean(c: dict) -> str:
    return str(c.get("text") or c.get("text_preview") or "").replace("\x00", "").strip()


def _cell_bbox(c: dict) -> tuple[float, float, float, float] | None:
    bb = c.get("bbox_pdf") or c.get("pdf_rect")
    if not isinstance(bb, list) or len(bb) < 4:
        return None
    vals = [float(v) for v in bb[:4]]
    return min(vals[0], vals[2]), min(vals[1], vals[3]), max(vals[0], vals[2]), max(vals[1], vals[3])


def revision_header_cell_evidence(cells: list[dict] | None) -> bool:
    """≥2 个变更强词出现在 cell 文本中。"""
    hits = 0
    for c in cells or []:
        t = _cell_text_clean(c)
        if not t:
            continue
        for m in _REVISION_STRONG.finditer(t):
            if m.group(0):
                hits += 1
                break
    return hits >= 2


def apply_revision_header_cell_gate(tags: list[str], cells: list[dict] | None) -> list[str]:
    out = list(tags or [])
    if TAG_REVISIONS not in out and TAG_REVISIONS_HEADER_ONLY not in out:
        return out
    if revision_header_cell_evidence(cells):
        return out
    return [t for t in out if t not in (TAG_REVISIONS, TAG_REVISIONS_HEADER_ONLY)]


def ensure_bom_from_cells(tags: list[str], cells: list[dict] | None, reason: str = "") -> list[str]:
    out = list(tags or [])
    if TAG_BOM in out or TAG_BOM_BODY_ONLY in out:
        return out
    joined = " ".join(_cell_text_clean(c) for c in (cells or []))
    if _BOM_HINT.search(joined) and not _PIPE_FLANGE.search(joined):
        out.append(TAG_BOM)
    return normalize_table_tags(out)


def ensure_revision_header_from_cells(tags: list[str], cells: list[dict] | None) -> list[str]:
    out = list(tags or [])
    if TAG_REVISIONS in out:
        return out
    if revision_header_cell_evidence(cells):
        out.append(TAG_REVISIONS)
    return normalize_table_tags(out)


def filter_invented_revision_rows(rows: list[dict[str, Any]], cells: list[dict] | None) -> list[dict[str, Any]]:
    if not rows:
        return rows
    if revision_header_cell_evidence(cells):
        return rows
    kept: list[dict[str, Any]] = []
    for row in rows:
        if row.get("_header_only"):
            continue
        kept.append(row)
    return kept


def refine_tags_with_cell_hints(tags: list[str], cells: list[dict] | None, reason: str = "") -> list[str]:
    out = normalize_table_tags(tags)
    joined = " ".join(_cell_text_clean(c) for c in (cells or []))
    if _PIPE_FLANGE.search(joined) and TAG_BOM in out:
        out = [t for t in out if t != TAG_BOM]
    out = ensure_bom_from_cells(out, cells, reason=reason)
    out = ensure_revision_header_from_cells(out, cells)
    out = apply_revision_header_cell_gate(out, cells)
    return normalize_table_tags(out)
