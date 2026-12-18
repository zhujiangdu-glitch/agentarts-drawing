"""PRT text.json 读取与坐标归一化（复用 DWG pages 规范）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from text_extract_service.dwg_text.table_io import (
    _as_float,
    _as_int,
    _clean_text,
    cell_bbox_pdf_pt,
    is_dwg_pages_format,
    load_dwg_json,
    normalize_dwg_document,
    normalize_bbox_pdf_pt,
)


def is_prt_chinese_table_format(data: dict[str, Any]) -> bool:
    """离线中文键：``表格[].Tables{}``。"""
    return isinstance(data.get("表格"), list)


def _chinese_cell_to_pages_cell(cell: dict[str, Any], *, unit: str = "pdf_pt") -> dict[str, Any] | None:
    props = cell.get("表格框属性") or {}
    bbox = props.get("bbox") or cell.get("bbox") or []
    bounds = cell_bbox_pdf_pt(bbox, unit=unit)
    if bounds is None:
        return None
    xmin, ymin, xmax, ymax = bounds
    text = _clean_text(props.get("文本内容") or cell.get("text"))
    return {
        "bbox": [xmin, ymin, xmax, ymax],
        "text": text,
        "row": props.get("合并起始行号"),
        "col": props.get("合并起始列号"),
        "row_end": props.get("合并终止行号"),
        "col_end": props.get("合并终止列号"),
        "font": {
            "family": cell.get("字体"),
            "size_pt": _as_float(cell.get("字号")),
        },
    }


def chinese_table_json_to_pages(data: dict[str, Any]) -> dict[str, Any]:
    """离线 ``表格`` 形态 → 标准 ``pages[].tables[].cells``。"""
    unit = "pdf_pt"
    pages_out: list[dict[str, Any]] = []
    global_table_index = 0
    tables_out: list[dict[str, Any]] = []

    for block in data.get("表格") or []:
        if not isinstance(block, dict):
            continue
        cells_out: list[dict[str, Any]] = []
        for _sheet, raw_cells in (block.get("Tables") or {}).items():
            for cell in raw_cells or []:
                if not isinstance(cell, dict):
                    continue
                norm = _chinese_cell_to_pages_cell(cell, unit=unit)
                if norm is None:
                    continue
                cells_out.append(norm)
        tables_out.append({
            "table_index": global_table_index,
            "page_index": 0,
            "cells": cells_out,
        })
        global_table_index += 1

    pages_out.append({
        "page_index": 0,
        "tables": tables_out,
    })
    return {
        "coordinate_unit": unit,
        "meta": data.get("meta") or {},
        "pages": pages_out,
    }


def load_prt_json(path: Path) -> dict[str, Any]:
    return load_dwg_json(path)


def normalize_prt_document(data: dict[str, Any]) -> dict[str, Any]:
    """统一 PRT text.json → 内部 pages 结构（bbox PDF pt）。"""
    if is_prt_chinese_table_format(data):
        data = chinese_table_json_to_pages(data)
    if not is_dwg_pages_format(data):
        raise ValueError("PRT text.json 缺少 pages 或 表格 结构")
    return normalize_dwg_document(data)


def page_needs_layout_fallback(doc: dict[str, Any], page_index: int) -> bool:
    """扁平 ``pages[].cells``（无 CAD tables）时需 Layout 兜底。"""
    for page in doc.get("pages") or []:
        if _as_int(page.get("page_index")) != page_index:
            continue
        return str(page.get("source_layout") or "") == "flat"
    return True


def cells_have_row_col(cells: list[dict[str, Any]]) -> bool:
    """是否具备合并行列号（可规则聚合明细/变更）。"""
    for cell in cells:
        if cell.get("row") is not None and cell.get("col") is not None:
            return True
    return False
