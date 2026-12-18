"""CAD text.json + 对齐 PDF 坐标叠加（8092 专用，无 pipeline_all 依赖）。"""

from __future__ import annotations

from pathlib import Path

import fitz
from PIL import Image, ImageDraw

from text_extract_service.dwg_text.table_io import build_page_viz_bounds, is_dwg_pages_format
from text_extract_service.prt_text.table_io import load_prt_json, normalize_prt_document

OUTPUT_DPI = 150
MAX_OUTPUT_PIXELS = 14000
BOX_COLORS_RGB = [
    (255, 0, 0),
    (0, 0, 255),
    (0, 128, 0),
    (255, 165, 0),
    (128, 0, 128),
]
CELL_LINE_WIDTH_PT = 0.8
BOX_LINE_WIDTH_PT = 1.2
LAYOUT_LINE_WIDTH_PT = 2.5
LAYOUT_COLORS = {
    "table": (255, 165, 0),
    "note": (0, 180, 120),
}


def draw_layout_regions_on_image(
    img: Image.Image,
    regions: list[dict],
    *,
    page_h: float,
    scale: float,
    line_width_pt: float = LAYOUT_LINE_WIDTH_PT,
) -> None:
    """绘制 Layout 推理的 table/note 外框（橙=table，绿=note）。"""
    draw = ImageDraw.Draw(img)
    line_px = max(2, round(line_width_pt * scale))
    for reg in regions:
        rect = reg.get("pdf_rect") or reg.get("layout_pdf_rect")
        if not rect or len(rect) < 4:
            continue
        x0, y0, x1, y1 = [float(v) for v in rect[:4]]
        rtype = str(reg.get("region_type") or "table").lower()
        color = LAYOUT_COLORS.get(rtype, LAYOUT_COLORS["table"])
        left = x0 * scale
        right = x1 * scale
        top = (page_h - y1) * scale
        bottom = (page_h - y0) * scale
        draw.rectangle([left, top, right, bottom], outline=color, width=line_px)


def render_scale_for_page(page_w: float, page_h: float) -> float:
    scale = OUTPUT_DPI / 72.0
    long_side_pt = max(page_w, page_h)
    if long_side_pt * scale > MAX_OUTPUT_PIXELS:
        scale = MAX_OUTPUT_PIXELS / long_side_pt
    return scale


def _render_page_image(pdf_path: Path, page_index: int, raster_scale: float) -> tuple[Image.Image, float, float, float]:
    doc = fitz.open(pdf_path)
    try:
        if page_index < 0 or page_index >= doc.page_count:
            raise IndexError(f"PDF 页码越界: {page_index}")
        page = doc[page_index]
        pw, ph = page.rect.width, page.rect.height
        pix = page.get_pixmap(matrix=fitz.Matrix(raster_scale, raster_scale), alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        return img, pw, ph, raster_scale
    finally:
        doc.close()


def draw_boxes_on_image(
    img: Image.Image,
    boxes: list[dict],
    *,
    page_h: float,
    scale: float,
    line_width_pt: float = BOX_LINE_WIDTH_PT,
    color_key: str = "table_index",
) -> None:
    draw = ImageDraw.Draw(img)
    line_px = max(1, round(line_width_pt * scale))
    for box in boxes:
        x0, y0, x1, y1 = box["pdf_rect"]
        idx = box.get(color_key, 0)
        color = BOX_COLORS_RGB[int(idx or 0) % len(BOX_COLORS_RGB)]
        left = x0 * scale
        right = x1 * scale
        top = (page_h - y1) * scale
        bottom = (page_h - y0) * scale
        draw.rectangle([left, top, right, bottom], outline=color, width=line_px)


def render_dwg_page_overlay(
    pdf_path: Path,
    doc: dict,
    page_index: int,
    out_path: Path,
    *,
    draw_cells: bool = False,
    layout_regions: list[dict] | None = None,
    draw_layout: bool = False,
) -> dict:
    table_bounds, cell_bounds = build_page_viz_bounds(doc, page_index)
    probe = fitz.open(pdf_path)
    try:
        page = probe[page_index]
        pw, ph = page.rect.width, page.rect.height
        raster_scale = render_scale_for_page(pw, ph)
    finally:
        probe.close()

    img, pw, ph, raster_scale = _render_page_image(pdf_path, page_index, raster_scale)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    mode = "base"
    if draw_cells:
        draw_boxes_on_image(
            img,
            cell_bounds,
            page_h=ph,
            scale=raster_scale,
            line_width_pt=CELL_LINE_WIDTH_PT,
            color_key="table_index",
        )
        mode = "cells"
    elif not draw_layout:
        draw_boxes_on_image(
            img,
            table_bounds,
            page_h=ph,
            scale=raster_scale,
            line_width_pt=BOX_LINE_WIDTH_PT,
            color_key="index",
        )
        mode = "tables"
    if draw_layout and layout_regions:
        draw_layout_regions_on_image(
            img,
            layout_regions,
            page_h=ph,
            scale=raster_scale,
        )
        mode = "cells_layout" if draw_cells else "layout"
    img.save(out_path)
    layout_bounds = []
    for reg in layout_regions or []:
        rect = reg.get("pdf_rect") or reg.get("layout_pdf_rect")
        if not rect or len(rect) < 4:
            continue
        layout_bounds.append({
            "region_index": reg.get("region_index"),
            "region_type": reg.get("region_type"),
            "pdf_rect": [float(v) for v in rect[:4]],
            "confidence": reg.get("confidence"),
            "cell_count": reg.get("cell_count"),
            "tags": list(reg.get("tags") or []),
            "tag_labels": list(reg.get("tag_labels") or []),
            "classify_method": reg.get("classify_method"),
            "classify_reason": reg.get("classify_reason"),
        })
    return {
        "page_index": page_index,
        "mode": mode,
        "page_w": pw,
        "page_h": ph,
        "output_px": [img.width, img.height],
        "render_dpi_effective": round(raster_scale * 72, 1),
        "tables_drawn": len(table_bounds),
        "cells_drawn": len(cell_bounds),
        "layout_regions_drawn": len(layout_bounds),
        "table_bounds": table_bounds,
        "cell_bounds": cell_bounds,
        "layout_bounds": layout_bounds,
        "out": str(out_path),
    }


def render_dwg_overlays(
    pdf_path: Path,
    json_path: Path,
    out_dir: Path,
    *,
    layout_regions_by_page: dict[int, list[dict]] | None = None,
) -> dict:
    raw = load_prt_json(json_path)
    if not is_dwg_pages_format(raw) and not raw.get("表格"):
        raise ValueError("不是 PRT pages/表格 格式 JSON")
    doc = normalize_prt_document(raw)
    pdf = fitz.open(pdf_path)
    page_count = pdf.page_count
    pdf.close()

    layout_by_page = layout_regions_by_page or {}
    pages_meta: list[dict] = []
    for page in doc["pages"]:
        pi = int(page["page_index"])
        if pi >= page_count:
            continue
        layout_regions = layout_by_page.get(pi) or []
        tables_path = out_dir / f"overlay_tables_p{pi}.png"
        cells_path = out_dir / f"overlay_cells_p{pi}.png"
        layout_path = out_dir / f"overlay_layout_p{pi}.png"
        cells_layout_path = out_dir / f"overlay_cells_layout_p{pi}.png"
        info_tables = render_dwg_page_overlay(pdf_path, doc, pi, tables_path, draw_cells=False)
        info_cells = render_dwg_page_overlay(pdf_path, doc, pi, cells_path, draw_cells=True)
        info_layout = None
        info_cells_layout = None
        if layout_regions:
            info_layout = render_dwg_page_overlay(
                pdf_path,
                doc,
                pi,
                layout_path,
                draw_cells=False,
                layout_regions=layout_regions,
                draw_layout=True,
            )
            info_cells_layout = render_dwg_page_overlay(
                pdf_path,
                doc,
                pi,
                cells_layout_path,
                draw_cells=True,
                layout_regions=layout_regions,
                draw_layout=True,
            )
        page_entry: dict = {
            "page_index": pi,
            "overlay_tables": str(tables_path.resolve()),
            "overlay_cells": str(cells_path.resolve()),
            "viz_meta": {"tables": info_tables, "cells": info_cells},
            "has_layout": bool(layout_regions),
            "layout_region_count": len(layout_regions),
        }
        if info_layout and info_cells_layout:
            page_entry["overlay_layout"] = str(layout_path.resolve())
            page_entry["overlay_cells_layout"] = str(cells_layout_path.resolve())
            page_entry["viz_meta"]["layout"] = info_layout
            page_entry["viz_meta"]["cells_layout"] = info_cells_layout
        pages_meta.append(page_entry)

    return {
        "stem": json_path.stem,
        "pdf": str(pdf_path.resolve()),
        "json": str(json_path.resolve()),
        "job_kind": "dwg",
        "coordinate_unit": doc.get("coordinate_unit", "pdf_pt"),
        "page_count": page_count,
        "pages": pages_meta,
        "table_count": doc.get("table_count", 0),
    }
