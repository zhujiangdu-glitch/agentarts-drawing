"""DWG 导出表格 JSON（pages 结构）读取与坐标归一化。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator

MM_TO_PT = 72.0 / 25.4
CELL_MIN_BBOX_PT = 0.5


def _parse_coordinate_unit(data: dict[str, Any]) -> str:
    unit = str(data.get("coordinate_unit") or "pdf_pt").strip().lower()
    if unit in {"mm", "millimeter", "millimetre"}:
        return "mm"
    return "pdf_pt"


def normalize_bbox_pdf_pt(bbox: list[Any]) -> tuple[float, float, float, float] | None:
    """bbox 已是 PDF pt（左下原点、Y 向上）。"""
    if not bbox or len(bbox) < 4:
        return None
    vals = [_as_float(v) for v in bbox[:4]]
    xmin, xmax = min(vals[0], vals[2]), max(vals[0], vals[2])
    ymin, ymax = min(vals[1], vals[3]), max(vals[1], vals[3])
    if xmax - xmin < CELL_MIN_BBOX_PT or ymax - ymin < CELL_MIN_BBOX_PT:
        return None
    return xmin, ymin, xmax, ymax


def bbox_mm_to_pdf_pt(bbox: list[Any]) -> tuple[float, float, float, float] | None:
    """兼容历史 mm 单位导出。"""
    if not bbox or len(bbox) < 4:
        return None
    vals = [_as_float(v) for v in bbox[:4]]
    pts = [v * MM_TO_PT for v in vals]
    xmin, xmax = min(pts[0], pts[2]), max(pts[0], pts[2])
    ymin, ymax = min(pts[1], pts[3]), max(pts[1], pts[3])
    if xmax - xmin < CELL_MIN_BBOX_PT or ymax - ymin < CELL_MIN_BBOX_PT:
        return None
    return xmin, ymin, xmax, ymax


def cell_bbox_pdf_pt(bbox: list[Any], *, unit: str = "pdf_pt") -> tuple[float, float, float, float] | None:
    if unit == "mm":
        return bbox_mm_to_pdf_pt(bbox)
    return normalize_bbox_pdf_pt(bbox)


def load_dwg_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def is_dwg_pages_format(data: dict[str, Any]) -> bool:
    return isinstance(data.get("pages"), list)


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).replace("\x00", "")


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _parse_font_size_pt(value: Any) -> float | None:
    """兼容 ``14`` / ``\"14\"`` / ``\"14pt\"``。"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = _clean_text(value).strip().lower().replace("pt", "").strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def table_corner_bounds_pdf_pt(cells: list[dict[str, Any]]) -> tuple[float, float, float, float] | None:
    xs: list[float] = []
    ys: list[float] = []
    for cell in cells:
        bb = cell.get("bbox_pdf")
        if not bb:
            continue
        xs.extend((bb[0], bb[2]))
        ys.extend((bb[1], bb[3]))
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def normalize_text_runs(raw: Any) -> list[dict[str, Any]]:
    """归一化 CAD ``text_runs``；空 / 非列表 → ``[]``。"""
    if not isinstance(raw, list) or not raw:
        return []
    out: list[dict[str, Any]] = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            continue
        text = _clean_text(item.get("text"))
        font = _clean_text(item.get("font") or item.get("family") or "")
        size = _parse_font_size_pt(item.get("font_size") or item.get("size_pt") or item.get("size"))
        color = item.get("font_color")
        if color is None:
            color = item.get("color")
        if isinstance(color, str):
            color = color.replace("\x00", "") or None
        run: dict[str, Any] = {
            "run_id": _as_int(item.get("run_id"), i),
            "text": text,
        }
        if font:
            run["font"] = font
        if size is not None:
            run["font_size"] = size
        if color is not None:
            run["font_color"] = color
        role = _clean_text(item.get("role") or "")
        if role:
            run["role"] = role
        out.append(run)
    return out


def text_runs_are_mixed(runs: list[dict[str, Any]]) -> bool:
    """多 run 且字体/字号/颜色不完全一致。"""
    if len(runs) <= 1:
        return False
    keys = ("font", "font_size", "font_color")
    first = runs[0]
    for r in runs[1:]:
        for k in keys:
            if r.get(k) != first.get(k):
                return True
    return False


def primary_font_from_text_runs(runs: list[dict[str, Any]]) -> tuple[Any, Any, Any]:
    """有 text_runs 时取「样式真值」代表：优先最长非空文本 run，否则第一条。"""
    if not runs:
        return None, None, None
    scored: list[tuple[int, int, dict[str, Any]]] = []
    for i, r in enumerate(runs):
        t = str(r.get("text") or "").strip()
        scored.append((len(t), -i, r))
    scored.sort(reverse=True)
    primary = scored[0][2]
    return primary.get("font"), primary.get("font_size"), primary.get("font_color")


def _normalize_one_cell(
    cell: dict[str, Any],
    *,
    unit: str,
    page_index: int,
    table_index: int,
    default_cell_index: int,
) -> dict[str, Any] | None:
    bounds = cell_bbox_pdf_pt(cell.get("bbox") or cell.get("bbox_pdf") or [], unit=unit)
    if bounds is None:
        return None
    xmin, ymin, xmax, ymax = bounds
    cell_index = _as_int(cell.get("cell_index"), default_cell_index)
    font_obj = cell.get("font") or {}
    if isinstance(font_obj, dict):
        family = _clean_text(font_obj.get("family"))
        size_pt = _parse_font_size_pt(font_obj.get("size_pt") or font_obj.get("size"))
        color = font_obj.get("color")
    else:
        family, size_pt, color = "", None, None

    text_runs = normalize_text_runs(cell.get("text_runs"))
    # 非空 text_runs：字体字号颜色以 runs 为准（覆盖外层 font）
    if text_runs:
        pf, ps, pc = primary_font_from_text_runs(text_runs)
        if pf is not None:
            family = _clean_text(pf)
        if ps is not None:
            size_pt = ps
        if pc is not None:
            color = pc

    text = _clean_text(cell.get("text"))
    out: dict[str, Any] = {
        "cell_index": cell_index,
        "table_index": table_index,
        "page_index": page_index,
        "text": text,
        "text_preview": text.replace("\n", " ")[:80],
        "row": cell.get("row"),
        "col": cell.get("col"),
        "row_end": cell.get("row_end"),
        "col_end": cell.get("col_end"),
        "bbox_pdf": [xmin, ymin, xmax, ymax],
        "pdf_rect": [xmin, ymin, xmax, ymax],
        "font": family or None,
        "font_size": size_pt if size_pt is not None else None,
        "font_color": color,
        "text_runs": text_runs,
    }
    if text_runs:
        out["text_runs_mixed"] = text_runs_are_mixed(text_runs)
    return out


def normalize_dwg_document(data: dict[str, Any]) -> dict[str, Any]:
    """将 DWG pages JSON 规范化为内部结构（bbox 统一为 PDF pt）。

    兼容：
    - 旧碎表：``pages[].tables[].cells``
    - 新全量扁平：``pages[].cells``（无 tables）→ 每页合成一张逻辑表
    """
    unit = _parse_coordinate_unit(data)
    pages_out: list[dict[str, Any]] = []
    global_table_index = 0

    for page in data.get("pages") or []:
        page_index = _as_int(page.get("page_index"))
        tables_out: list[dict[str, Any]] = []
        raw_tables = list(page.get("tables") or [])
        flat_cells = page.get("cells")

        # 新格式：页级全量 cells，无碎表
        if flat_cells is not None and not raw_tables:
            cells_out: list[dict[str, Any]] = []
            for cell in flat_cells or []:
                if not isinstance(cell, dict):
                    continue
                norm = _normalize_one_cell(
                    cell,
                    unit=unit,
                    page_index=page_index,
                    table_index=global_table_index,
                    default_cell_index=len(cells_out),
                )
                if norm is None:
                    continue
                cells_out.append(norm)
            tables_out.append({
                "table_index": global_table_index,
                "page_index": page_index,
                "cells": cells_out,
            })
            global_table_index += 1
            pages_out.append({
                "page_index": page_index,
                "tables": tables_out,
                "source_layout": "flat",
            })
            continue

        for table in raw_tables:
            raw_cells = table.get("cells") or []
            cells_out = []
            for cell in raw_cells:
                if not isinstance(cell, dict):
                    continue
                norm = _normalize_one_cell(
                    cell,
                    unit=unit,
                    page_index=page_index,
                    table_index=global_table_index,
                    default_cell_index=len(cells_out),
                )
                if norm is None:
                    continue
                cells_out.append(norm)

            tables_out.append({
                "table_index": global_table_index,
                "page_index": page_index,
                "cells": cells_out,
            })
            global_table_index += 1

        pages_out.append({
            "page_index": page_index,
            "tables": tables_out,
            "source_layout": "fragmented",
        })

    return {
        "coordinate_unit": unit,
        "pages": pages_out,
        "table_count": global_table_index,
    }


def iter_page_tables(doc: dict[str, Any], page_index: int) -> Iterator[dict[str, Any]]:
    for page in doc.get("pages") or []:
        if _as_int(page.get("page_index")) != page_index:
            continue
        yield from page.get("tables") or []


def build_page_viz_bounds(doc: dict[str, Any], page_index: int) -> tuple[list[dict], list[dict]]:
    table_bounds: list[dict] = []
    cell_bounds: list[dict] = []

    for table in iter_page_tables(doc, page_index):
        ti = _as_int(table.get("table_index"))
        cells = table.get("cells") or []
        corner = table_corner_bounds_pdf_pt(cells)
        if corner is not None:
            xmin, ymin, xmax, ymax = corner
            table_bounds.append({
                "index": ti,
                "table_index": ti,
                "page_index": page_index,
                "pdf_rect": [xmin, ymin, xmax, ymax],
            })

        for cell in cells:
            entry = {
                "table_index": ti,
                "cell_index": _as_int(cell.get("cell_index")),
                "page_index": page_index,
                "text": cell.get("text", ""),
                "text_preview": cell.get("text_preview", ""),
                "font": cell.get("font"),
                "font_size": cell.get("font_size"),
                "font_color": cell.get("font_color"),
                "row": cell.get("row"),
                "col": cell.get("col"),
                "row_end": cell.get("row_end"),
                "col_end": cell.get("col_end"),
                "pdf_rect": list(cell.get("pdf_rect") or cell.get("bbox_pdf") or []),
            }
            runs = cell.get("text_runs") or []
            if runs:
                entry["text_runs"] = list(runs)
                if cell.get("text_runs_mixed") is not None:
                    entry["text_runs_mixed"] = cell.get("text_runs_mixed")
            cell_bounds.append(entry)

    return table_bounds, cell_bounds
