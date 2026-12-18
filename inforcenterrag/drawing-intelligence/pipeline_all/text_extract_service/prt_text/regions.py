"""PRT 逻辑区划分：CAD tables 直出 或 Layout 兜底。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from text_extract_service.dwg_text.layout_assign import assign_page
from text_extract_service.dwg_text.table_io import table_corner_bounds_pdf_pt
from text_extract_service.prt_text.table_io import page_needs_layout_fallback


def _prepare_region_cells(
    cells: list[dict[str, Any]],
    *,
    region_index: int,
    table_index: int,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for local_idx, cell in enumerate(cells):
        nc = dict(cell)
        nc["region_index"] = region_index
        nc["local_cell_index"] = local_idx
        nc["table_index"] = region_index
        nc["cell_index"] = local_idx
        nc["orig_table_index"] = table_index
        nc["id"] = f"{region_index}_{local_idx}"
        nc["dwg_orig_id"] = nc["id"]
        if nc.get("pdf_rect") is None and nc.get("bbox_pdf"):
            nc["pdf_rect"] = list(nc["bbox_pdf"])
        out.append(nc)
    return out


def build_regions_from_cad_tables(
    doc: dict[str, Any],
    page_index: int,
) -> dict[str, Any]:
    """每 CAD table 作为一个 logical region（bounds = cells union）。"""
    logical_regions: list[dict[str, Any]] = []
    unassigned: list[dict[str, Any]] = []
    region_index = 0

    for page in doc.get("pages") or []:
        if int(page.get("page_index", 0)) != page_index:
            continue
        for table in page.get("tables") or []:
            cells = list(table.get("cells") or [])
            corner = table_corner_bounds_pdf_pt(cells)
            if corner is None or not cells:
                continue
            ti = int(table.get("table_index", region_index))
            region_cells = _prepare_region_cells(cells, region_index=region_index, table_index=ti)
            logical_regions.append({
                "region_index": region_index,
                "region_type": "table",
                "pdf_rect": list(corner),
                "layout_pdf_rect": list(corner),
                "cells": region_cells,
                "cell_count": len(region_cells),
                "orig_table_indices": [ti],
                "region_source": "cad_tables",
            })
            region_index += 1
        break

    return {
        "logical_regions": logical_regions,
        "unassigned": unassigned,
        "region_source": "cad_tables",
        "assignment_path": "",
        "layout_vis": "",
        "overlay_assigned": "",
    }


def resolve_page_regions(
    pdf_path: Path,
    doc: dict[str, Any],
    page_index: int,
    layout_dir: Path,
    *,
    layout_model: Any,
    weights: Path | None,
    dpi: int,
    tolerance_pt: float,
    min_overlap: float,
    layout_fallback: bool,
    layout_api: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """有 CAD tables → 直出；扁平 cells → Layout 兜底（若开启）。"""
    if not page_needs_layout_fallback(doc, page_index):
        return build_regions_from_cad_tables(doc, page_index)

    if not layout_fallback:
        raise ValueError(
            f"页 {page_index} 为扁平 cells 且 prt_text.layout_fallback=false，无法定区"
        )

    return assign_page(
        pdf_path,
        doc,
        page_index,
        layout_dir,
        layout_model=layout_model,
        weights=weights,
        dpi=dpi,
        tolerance_pt=tolerance_pt,
        min_overlap=min_overlap,
        layout_api=layout_api,
    )
