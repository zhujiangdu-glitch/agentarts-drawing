"""文本区域字段名 → 条目索引与坐标定位。"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple


def _norm(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "").strip()).lower()


def _box_from_row(row: Dict[str, Any]) -> Optional[List[float]]:
    bb = row.get("box_page_norm")
    if isinstance(bb, list) and len(bb) == 4:
        return [float(v) for v in bb]
    return None


def _tech_text(item: Any) -> str:
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        return str(item.get("text") or "")
    return ""


def _match_title_block(items: List[Any], field_name: str) -> Optional[Tuple[int, List[float]]]:
    q = _norm(field_name)
    if not q:
        return None
    for i, row in enumerate(items):
        if not isinstance(row, dict):
            continue
        label = _norm(row.get("label"))
        value = _norm(row.get("value"))
        if q == label or q == value or q in label or q in value or label in q or value in q:
            bb = _box_from_row(row)
            if bb:
                return i, bb
    return None


def _match_table_rows(items: List[Any], field_name: str) -> Optional[Tuple[int, List[float]]]:
    q = _norm(field_name)
    if not q:
        return None

    def _row_box(row: Dict[str, Any], prefer_col: str = "") -> Optional[List[float]]:
        if prefer_col:
            col_bb = row.get(f"{prefer_col}_box_page_norm")
            if isinstance(col_bb, list) and len(col_bb) >= 4:
                return [float(x) for x in col_bb[:4]]
            # 列名模糊：单重量 / 质量 / 总重量
            pref = _norm(prefer_col)
            for k, v in row.items():
                if str(k).endswith("_box_page_norm"):
                    continue
                kt = _norm(k)
                if pref == kt or pref in kt or kt in pref:
                    bb = row.get(f"{k}_box_page_norm")
                    if isinstance(bb, list) and len(bb) >= 4:
                        return [float(x) for x in bb[:4]]
        return _box_from_row(row)

    def _find_by_serial(serial: str, col_hint: str = "") -> Optional[Tuple[int, List[float]]]:
        sn = _norm(serial)
        if not sn:
            return None
        for i, row in enumerate(items):
            if not isinstance(row, dict):
                continue
            if _norm(row.get("序号")) != sn:
                continue
            bb = _row_box(row, col_hint)
            if bb:
                return i, bb
        return None

    # 稳定 item 引用：row:2 / row:2 数量
    m_ref = re.match(r"row\s*:\s*(\d+)\b(?:\s+(.+))?", field_name.strip(), re.I)
    if m_ref:
        idx = int(m_ref.group(1))
        if 0 <= idx < len(items):
            row = items[idx]
            if isinstance(row, dict):
                col_hint = (m_ref.group(2) or "").strip()
                bb = _row_box(row, col_hint) if col_hint else _box_from_row(row)
                if bb:
                    return idx, bb
                # 命中行但无框：仍返回 index，坐标留给调用方用区框兜底
                return idx, [0.0, 0.0, 0.0, 0.0]

    # 「第 N 行」
    m = re.search(r"(?:第\s*)?(\d+)\s*(?:行|条|项)", field_name)
    if m:
        idx = int(m.group(1))
        if 1 <= idx <= len(items):
            row = items[idx - 1]
            if isinstance(row, dict):
                bb = _box_from_row(row)
                if bb:
                    return idx - 1, bb

    # LLM 常见：序号17-5 单重量 / 序号 17-5 总重量
    m2 = re.search(r"序号\s*([^\s，,;；]+)\s+(.+)$", field_name.strip())
    if m2:
        hit = _find_by_serial(m2.group(1), m2.group(2).strip())
        if hit:
            return hit

    # 仅序号：序号17-5
    m3 = re.search(r"序号\s*([^\s，,;；]+)", field_name.strip())
    if m3:
        hit = _find_by_serial(m3.group(1))
        if hit:
            return hit

    # 回退：按单元格文本/列名模糊匹配（短数字不做 substring，避免误命中）
    for i, row in enumerate(items):
        if not isinstance(row, dict):
            continue
        for k, v in row.items():
            if str(k).startswith("_") or str(k).endswith("_ocr_line_indices"):
                continue
            if str(k).endswith("_box_page_norm"):
                continue
            kt = _norm(k)
            vt = _norm(v)
            if not vt and not kt:
                continue
            exact = q == kt or q == vt
            soft = (len(q) >= 2 and (q in kt or kt in q)) or (len(vt) >= 2 and (q in vt or vt in q))
            if not (exact or soft):
                continue
            col_bb = row.get(f"{k}_box_page_norm")
            if isinstance(col_bb, list) and len(col_bb) >= 4:
                return i, [float(x) for x in col_bb[:4]]
            bb = _box_from_row(row)
            if bb:
                return i, bb
    return None


def _match_technical(items: List[Any], field_name: str) -> Optional[Tuple[int, List[float]]]:
    q = _norm(field_name)
    if not q:
        return None

    m = re.search(r"(?:第\s*)?(\d+)\s*(?:条|项|点)?", field_name)
    if m:
        idx = int(m.group(1))
        if 1 <= idx <= len(items):
            item = items[idx - 1]
            if isinstance(item, dict):
                bb = _box_from_row(item)
                if bb:
                    return idx - 1, bb

    for i, item in enumerate(items):
        text = _tech_text(item)
        t = _norm(text)
        if not t:
            continue
        if q == t or q in t or t in q or text.strip().startswith(field_name.strip()):
            if isinstance(item, dict):
                bb = _box_from_row(item)
                if bb:
                    return i, bb
    return None


def locate_text_field(
    area: str,
    items: Any,
    field_name: str,
) -> Optional[Tuple[int, List[float]]]:
    """在指定文本区域内按 field_name 定位条目，返回 (index, box_page_norm)。"""
    if not field_name or not isinstance(items, list):
        return None
    if area == "title_block":
        return _match_title_block(items, field_name)
    if area in ("bom", "revisions"):
        return _match_table_rows(items, field_name)
    if area == "technical_requirements":
        return _match_technical(items, field_name)
    return None
