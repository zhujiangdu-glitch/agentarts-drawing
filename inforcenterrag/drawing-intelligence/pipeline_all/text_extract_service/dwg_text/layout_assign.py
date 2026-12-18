#!/usr/bin/env python3
"""DWG Layout 定区 + cell 面积交汇归属。

将 PDF 版面检出的 table/note 框作为逻辑区域，把 DWG cell（忽略原 table_index）
按与区域框的面积交汇比例（∩ / cell 面积）归属；低于 min_overlap 记 unassigned。
多框命中时取面积更小的框。不做 OCR 匹配。
供 prt_table_review_service / structure_dwg_tables 调用。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import fitz
from PIL import Image, ImageDraw

from text_extract_service.dwg_text.table_io import (
    is_dwg_pages_format,
    load_dwg_json,
    normalize_dwg_document,
    table_corner_bounds_pdf_pt,
)

BOX_COLORS_RGB = [
    (255, 0, 0),
    (0, 0, 255),
    (0, 128, 0),
    (255, 165, 0),
    (128, 0, 128),
]


def render_scale_for_page(page_w: float, page_h: float, *, dpi: int = 150, max_pixels: int = 14000) -> float:
    long_side = max(page_w, page_h)
    if long_side <= 0:
        return dpi / 72.0
    scale = dpi / 72.0
    if max(page_w, page_h) * scale > max_pixels:
        scale = max_pixels / max(page_w, page_h)
    return scale

ASSIGN_TOLERANCE_PT = float(os.environ.get("DWG_ASSIGN_TOLERANCE_PT", "2.0"))
# 默认值；实际以调用时 os.environ / 入参为准（启动后 yaml 才可能写入 env）
ASSIGN_MIN_OVERLAP = float(os.environ.get("DWG_ASSIGN_MIN_OVERLAP", "0.5"))
LAYOUT_IMGSZ = int(os.environ.get("DWG_LAYOUT_IMGSZ", "1280"))
LAYOUT_CONF = float(os.environ.get("DWG_LAYOUT_CONF", "0.5"))
LAYOUT_RASTER_DPI = int(os.environ.get("DWG_LAYOUT_DPI", "150"))


def _assign_min_overlap() -> float:
    return float(os.environ.get("DWG_ASSIGN_MIN_OVERLAP", "0.5"))


def _assign_tolerance_pt() -> float:
    return float(os.environ.get("DWG_ASSIGN_TOLERANCE_PT", "2.0"))

UNASSIGNED_COLOR = (128, 128, 128)
LAYOUT_BOX_COLOR = (255, 165, 0)


def resolve_layout_weights(explicit: str | Path | None = None) -> Path:
    """解析 Layout 权重路径（环境变量 / models_cache / 本地 assets）。"""
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get("DWG_LAYOUT_WEIGHTS") or os.environ.get("LAYOUT_WEIGHTS")
    if env:
        candidates.append(Path(env).expanduser())

    here = Path(__file__).resolve()
    pipeline_all = here.parents[1]
    di_pipeline = (
        here.parents[2]
        / "InforCenterRAG"
        / "drawing-intelligence"
        / "pipeline_all"
    )
    candidates.extend([
        pipeline_all / "models_cache" / "weights" / "layout_best.pt",
        di_pipeline / "models_cache" / "weights" / "layout_best.pt",
        here.parent
        / "文本区域信息提取"
        / "text_extract_service"
        / "assets"
        / "layout_dec"
        / "best.pt",
        here.parent / "vlm提取文本区域坐标" / "layout_dec" / "best.pt",
        pipeline_all / "vlm提取文本区域坐标" / "layout_dec" / "best.pt",
    ])
    for path in candidates:
        if path.is_file():
            return path.resolve()
    tried = ", ".join(str(p) for p in candidates)
    raise FileNotFoundError(f"未找到 Layout 权重；已尝试: {tried}")


def create_layout_model(weights: Path | None = None) -> Any:
    del weights
    raise RuntimeError(
        "版面检测已迁到 AI 模型服务，请传 layout_api=default_layout_api()，勿在本进程加载权重"
    )


def render_page_pil(
    pdf_path: Path,
    page_index: int,
    *,
    dpi: int = LAYOUT_RASTER_DPI,
) -> tuple[Image.Image, float, float, float]:
    """渲染 PDF 页；返回 (img, page_w_pt, page_h_pt, scale=px_per_pt)。"""
    doc = fitz.open(pdf_path)
    try:
        page = doc[page_index]
        pw, ph = float(page.rect.width), float(page.rect.height)
        scale = dpi / 72.0
        long_side = max(pw, ph) * scale
        if long_side > 14000:
            scale = 14000 / max(pw, ph)
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        return img, pw, ph, scale
    finally:
        doc.close()


def pixel_xyxy_to_pdf_pt(
    xyxy: list[float] | tuple[float, float, float, float],
    *,
    page_w_pt: float,
    page_h_pt: float,
    page_w_px: int,
    page_h_px: int,
) -> tuple[float, float, float, float]:
    """像素 xyxy（左上原点、Y 向下）→ PDF pt（左下原点、Y 向上）。"""
    x0, y0, x1, y1 = [float(v) for v in xyxy[:4]]
    sx = page_w_pt / max(page_w_px, 1)
    sy = page_h_pt / max(page_h_px, 1)
    xmin_pt = min(x0, x1) * sx
    xmax_pt = max(x0, x1) * sx
    # 像素 y 向下 → PDF y 向上
    y_top_pt = page_h_pt - min(y0, y1) * sy
    y_bot_pt = page_h_pt - max(y0, y1) * sy
    ymin_pt, ymax_pt = min(y_bot_pt, y_top_pt), max(y_bot_pt, y_top_pt)
    return xmin_pt, ymin_pt, xmax_pt, ymax_pt


def pdf_pt_to_pixel_xyxy(
    pdf_rect: list[float] | tuple[float, float, float, float],
    *,
    page_h_pt: float,
    scale: float,
) -> tuple[float, float, float, float]:
    xmin, ymin, xmax, ymax = [float(v) for v in pdf_rect[:4]]
    left = xmin * scale
    right = xmax * scale
    top = (page_h_pt - ymax) * scale
    bottom = (page_h_pt - ymin) * scale
    return left, top, right, bottom


def run_layout_on_image(
    page_img: Image.Image,
    model: Any,
    *,
    imgsz: int = LAYOUT_IMGSZ,
    conf: float = LAYOUT_CONF,
    layout_api: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        page_img.save(tmp_path)
        api = layout_api if layout_api and layout_api.get("base_url") else None
        if api is None:
            from pipeline_shared.ai_model_client import default_layout_api

            api = default_layout_api()
        from pipeline_shared.layout_client import fetch_layout_detections

        return fetch_layout_detections(
            str(tmp_path),
            base_url=str(api["base_url"]),
            conf=conf,
            mode=str(api.get("mode") or "upload"),
            timeout_sec=int(api.get("timeout_sec") or 180),
        )
    finally:
        tmp_path.unlink(missing_ok=True)


def flatten_page_cells(doc: dict[str, Any], page_index: int) -> list[dict[str, Any]]:
    """打平一页全部 DWG cell，忽略碎 table 边界；稳定 id={orig_table}_{cell}。"""
    out: list[dict[str, Any]] = []
    for page in doc.get("pages") or []:
        if int(page.get("page_index", -1)) != page_index:
            continue
        for table in page.get("tables") or []:
            orig_ti = int(table.get("table_index", 0))
            for cell in table.get("cells") or []:
                bb = cell.get("bbox_pdf") or cell.get("pdf_rect")
                if not bb or len(bb) < 4:
                    continue
                xmin, ymin, xmax, ymax = [float(v) for v in bb[:4]]
                # clamp degenerate
                if xmax < xmin:
                    xmin, xmax = xmax, xmin
                if ymax < ymin:
                    ymin, ymax = ymax, ymin
                ci = int(cell.get("cell_index", len(out)))
                cid = f"{orig_ti}_{ci}"
                out.append({
                    "id": cid,
                    "dwg_orig_id": cid,
                    "orig_table_index": orig_ti,
                    "orig_cell_index": ci,
                    "cell_index": ci,
                    "table_index": orig_ti,
                    "page_index": page_index,
                    "text": str(cell.get("text") or ""),
                    "text_preview": str(cell.get("text_preview") or cell.get("text") or "")[:80],
                    "font": cell.get("font"),
                    "font_size": cell.get("font_size"),
                    "font_color": cell.get("font_color"),
                    "bbox_pdf": [xmin, ymin, xmax, ymax],
                    "pdf_rect": [xmin, ymin, xmax, ymax],
                    "cx": (xmin + xmax) / 2.0,
                    "cy": (ymin + ymax) / 2.0,
                })
                runs = cell.get("text_runs") or []
                if runs:
                    out[-1]["text_runs"] = list(runs)
                    if cell.get("text_runs_mixed") is not None:
                        out[-1]["text_runs_mixed"] = cell.get("text_runs_mixed")
    return out


def _point_in_rect(
    cx: float,
    cy: float,
    rect: tuple[float, float, float, float],
    *,
    tol: float,
) -> bool:
    xmin, ymin, xmax, ymax = rect
    return (xmin - tol) <= cx <= (xmax + tol) and (ymin - tol) <= cy <= (ymax + tol)


def _rect_area(rect: tuple[float, float, float, float]) -> float:
    return max(0.0, rect[2] - rect[0]) * max(0.0, rect[3] - rect[1])


def _expand_rect(
    rect: tuple[float, float, float, float],
    tol: float,
) -> tuple[float, float, float, float]:
    if tol <= 0:
        return rect
    return (rect[0] - tol, rect[1] - tol, rect[2] + tol, rect[3] + tol)


def _intersection_area(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> float:
    x0 = max(a[0], b[0])
    y0 = max(a[1], b[1])
    x1 = min(a[2], b[2])
    y1 = min(a[3], b[3])
    return max(0.0, x1 - x0) * max(0.0, y1 - y0)


def cell_region_overlap_ratio(
    cell_rect: tuple[float, float, float, float],
    region_rect: tuple[float, float, float, float],
    *,
    tolerance_pt: float = 0.0,
) -> float:
    """交∩面积 / cell 面积；region 可按 tolerance_pt 外扩。"""
    cell_area = _rect_area(cell_rect)
    if cell_area <= 0:
        return 0.0
    expanded = _expand_rect(region_rect, tolerance_pt)
    return _intersection_area(cell_rect, expanded) / cell_area


def _cell_pdf_rect(cell: dict[str, Any]) -> tuple[float, float, float, float] | None:
    raw = cell.get("pdf_rect") or cell.get("bbox_pdf")
    if not raw or len(raw) < 4:
        return None
    return (float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3]))


def assign_cells_to_regions(
    cells: list[dict[str, Any]],
    regions: list[dict[str, Any]],
    *,
    tolerance_pt: float | None = None,
    min_overlap: float | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """按面积交汇比例归属 Layout 框；比例 < min_overlap 不归属。

    多框同时满足时取区域面积更小者。返回 (logical_regions, unassigned_cells)。
    每个 logical region 含 cells（重编号 local id=region_index_local）。
    """
    tol = _assign_tolerance_pt() if tolerance_pt is None else float(tolerance_pt)
    thr = _assign_min_overlap() if min_overlap is None else float(min_overlap)
    region_cells: dict[int, list[dict[str, Any]]] = {i: [] for i in range(len(regions))}
    unassigned: list[dict[str, Any]] = []

    for cell in cells:
        cell_rect = _cell_pdf_rect(cell)
        hits: list[tuple[int, float, float]] = []  # (idx, region_area, overlap)
        if cell_rect is not None:
            for i, reg in enumerate(regions):
                rect = tuple(reg["pdf_rect"])  # type: ignore[arg-type]
                ratio = cell_region_overlap_ratio(
                    cell_rect, rect, tolerance_pt=tol,
                )
                if ratio >= thr:
                    hits.append((i, _rect_area(rect), ratio))
        if not hits:
            unassigned.append(dict(cell))
            continue
        # 更小区域优先；同面积取交汇比例更高者
        hits.sort(key=lambda x: (x[1], -x[2], x[0]))
        region_cells[hits[0][0]].append(dict(cell))

    logical: list[dict[str, Any]] = []
    for i, reg in enumerate(regions):
        raw_cells = region_cells[i]
        local_cells: list[dict[str, Any]] = []
        for local_idx, c in enumerate(raw_cells):
            nc = dict(c)
            nc["region_index"] = i
            nc["local_cell_index"] = local_idx
            nc["id"] = f"{i}_{local_idx}"
            nc["table_index"] = i
            nc["cell_index"] = local_idx
            local_cells.append(nc)
        corner = table_corner_bounds_pdf_pt(local_cells)
        if corner is None:
            corner = tuple(reg["pdf_rect"])  # type: ignore[assignment]
        logical.append({
            "region_index": i,
            "table_index": i,
            "region_type": reg.get("region_type", "table"),
            "layout_confidence": reg.get("confidence"),
            "layout_pdf_rect": list(reg["pdf_rect"]),
            "pdf_rect": list(corner),
            "page_index": reg.get("page_index", 0),
            "cell_count": len(local_cells),
            "cells": local_cells,
            "orig_table_indices": sorted({int(c["orig_table_index"]) for c in local_cells}),
        })
    return logical, unassigned


def detections_to_layout_regions(
    detections: list[dict[str, Any]],
    *,
    page_index: int,
    page_w_pt: float,
    page_h_pt: float,
    page_w_px: int,
    page_h_px: int,
    include_note: bool = True,
) -> list[dict[str, Any]]:
    """Layout 检测 → table/note 区域（PDF pt）。

    note 默认纳入，供技术要求轨归属；可用 include_note=False 退回仅 table。
    """
    regions: list[dict[str, Any]] = []
    for det in detections:
        name = str(det.get("class_name") or "").lower()
        if name == "table":
            region_type = "table"
        elif include_note and name == "note":
            region_type = "note"
        else:
            continue
        pdf_rect = pixel_xyxy_to_pdf_pt(
            det["xyxy"],
            page_w_pt=page_w_pt,
            page_h_pt=page_h_pt,
            page_w_px=page_w_px,
            page_h_px=page_h_px,
        )
        regions.append({
            "region_type": region_type,
            "confidence": float(det.get("confidence") or 0),
            "xyxy_px": list(det["xyxy"]),
            "pdf_rect": list(pdf_rect),
            "page_index": page_index,
        })
    # table 优先按面积大→小，同类型内自上而下
    regions.sort(
        key=lambda r: (
            0 if r["region_type"] == "table" else 1,
            -_rect_area(tuple(r["pdf_rect"])),
            -r["pdf_rect"][3],
            r["pdf_rect"][0],
        )
    )
    return regions


def detections_to_table_regions(
    detections: list[dict[str, Any]],
    *,
    page_index: int,
    page_w_pt: float,
    page_h_pt: float,
    page_w_px: int,
    page_h_px: int,
) -> list[dict[str, Any]]:
    """兼容旧名：默认含 note。"""
    return detections_to_layout_regions(
        detections,
        page_index=page_index,
        page_w_pt=page_w_pt,
        page_h_pt=page_h_pt,
        page_w_px=page_w_px,
        page_h_px=page_h_px,
        include_note=True,
    )


def draw_assignment_overlay(
    page_img: Image.Image,
    *,
    page_h_pt: float,
    scale: float,
    logical_regions: list[dict[str, Any]],
    unassigned: list[dict[str, Any]],
    draw_layout_boxes: bool = True,
) -> Image.Image:
    img = page_img.copy()
    draw = ImageDraw.Draw(img)
    line_px = max(2, round(1.5 * scale))

    for reg in logical_regions:
        ri = int(reg["region_index"])
        color = BOX_COLORS_RGB[ri % len(BOX_COLORS_RGB)]
        if draw_layout_boxes:
            layout_rect = reg.get("layout_pdf_rect") or reg.get("pdf_rect")
            if layout_rect:
                l, t, r, b = pdf_pt_to_pixel_xyxy(layout_rect, page_h_pt=page_h_pt, scale=scale)
                draw.rectangle([l, t, r, b], outline=LAYOUT_BOX_COLOR, width=max(1, line_px - 1))
        for cell in reg.get("cells") or []:
            l, t, r, b = pdf_pt_to_pixel_xyxy(cell["pdf_rect"], page_h_pt=page_h_pt, scale=scale)
            draw.rectangle([l, t, r, b], outline=color, width=line_px)

    for cell in unassigned:
        l, t, r, b = pdf_pt_to_pixel_xyxy(cell["pdf_rect"], page_h_pt=page_h_pt, scale=scale)
        draw.rectangle([l, t, r, b], outline=UNASSIGNED_COLOR, width=line_px)

    return img


def _write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def _coalesce_by_orig_table(
    logical: list[dict[str, Any]],
    unassigned: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """若某 orig_table 的多数 cell 已在某逻辑区，则把未归属的同表 cell 并入该区。"""
    if not unassigned or not logical:
        return logical, unassigned

    # orig_table -> region_index counts among assigned
    votes: dict[int, dict[int, int]] = {}
    for reg in logical:
        ri = int(reg["region_index"])
        for c in reg.get("cells") or []:
            ot = int(c.get("orig_table_index", -1))
            votes.setdefault(ot, {})
            votes[ot][ri] = votes[ot].get(ri, 0) + 1

    still: list[dict[str, Any]] = []
    for cell in unassigned:
        ot = int(cell.get("orig_table_index", -1))
        tallies = votes.get(ot) or {}
        if not tallies:
            still.append(cell)
            continue
        best_ri = max(tallies.items(), key=lambda x: x[1])[0]
        total_assigned = sum(tallies.values())
        if tallies[best_ri] < max(1, (total_assigned + 1) // 2):
            still.append(cell)
            continue
        # append into region
        for reg in logical:
            if int(reg["region_index"]) != best_ri:
                continue
            nc = dict(cell)
            local_idx = len(reg["cells"])
            nc["region_index"] = best_ri
            nc["local_cell_index"] = local_idx
            nc["table_index"] = best_ri
            nc["cell_index"] = local_idx
            nc["id"] = f"{best_ri}_{local_idx}"
            reg["cells"].append(nc)
            reg["cell_count"] = len(reg["cells"])
            ots = set(reg.get("orig_table_indices") or [])
            ots.add(ot)
            reg["orig_table_indices"] = sorted(ots)
            corner = table_corner_bounds_pdf_pt(reg["cells"])
            if corner is not None:
                reg["pdf_rect"] = list(corner)
            break
    return logical, still


def assign_page(
    pdf_path: Path,
    doc: dict[str, Any],
    page_index: int,
    out_dir: Path,
    *,
    layout_model: Any | None = None,
    weights: Path | None = None,
    dpi: int = LAYOUT_RASTER_DPI,
    tolerance_pt: float | None = None,
    min_overlap: float | None = None,
    layout_api: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """单页：Layout → 面积交汇归属 → 写出 detections / assignment / overlay。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    tol = _assign_tolerance_pt() if tolerance_pt is None else float(tolerance_pt)
    overlap = _assign_min_overlap() if min_overlap is None else float(min_overlap)
    page_img, page_w_pt, page_h_pt, scale = render_page_pil(pdf_path, page_index, dpi=dpi)
    page_w_px, page_h_px = page_img.size

    detections = run_layout_on_image(page_img, None, layout_api=layout_api)
    _write_json(out_dir / "detections.json", {
        "page_index": page_index,
        "width_px": page_w_px,
        "height_px": page_h_px,
        "page_w_pt": page_w_pt,
        "page_h_pt": page_h_pt,
        "dpi_effective": round(scale * 72, 1),
        "detection_count": len(detections),
        "detections": detections,
    })

    regions = detections_to_table_regions(
        detections,
        page_index=page_index,
        page_w_pt=page_w_pt,
        page_h_pt=page_h_pt,
        page_w_px=page_w_px,
        page_h_px=page_h_px,
    )
    cells = flatten_page_cells(doc, page_index)
    # clamp cell centers loosely to page for outside-box cells still try assign
    for c in cells:
        c["cx"] = min(max(c["cx"], -tol), page_w_pt + tol)
        c["cy"] = min(max(c["cy"], -tol), page_h_pt + tol)

    logical_all, unassigned = assign_cells_to_regions(
        cells, regions, tolerance_pt=tol, min_overlap=overlap,
    )
    # 碎表时代：同 orig_table 多数已归属则并入；扁平全量 cells 跳过（避免未归属被吸进最大表区）
    page_meta = next(
        (p for p in (doc.get("pages") or []) if int(p.get("page_index", -1)) == page_index),
        {},
    )
    if str(page_meta.get("source_layout") or "") != "flat":
        logical_all, unassigned = _coalesce_by_orig_table(logical_all, unassigned)

    # 空 Layout 框不进入结构化（仍记入 assignment.empty_regions）
    empty_regions = [r for r in logical_all if int(r.get("cell_count") or 0) == 0]
    logical = [r for r in logical_all if int(r.get("cell_count") or 0) > 0]
    # 重编号 region_index / cell id，保证连续
    renumbered: list[dict[str, Any]] = []
    for new_i, reg in enumerate(logical):
        cells_r = []
        for local_idx, c in enumerate(reg.get("cells") or []):
            nc = dict(c)
            nc["region_index"] = new_i
            nc["local_cell_index"] = local_idx
            nc["table_index"] = new_i
            nc["cell_index"] = local_idx
            nc["id"] = f"{new_i}_{local_idx}"
            cells_r.append(nc)
        nr = dict(reg)
        nr["region_index"] = new_i
        nr["table_index"] = new_i
        nr["cells"] = cells_r
        nr["cell_count"] = len(cells_r)
        renumbered.append(nr)
    logical = renumbered

    overlay = draw_assignment_overlay(
        page_img,
        page_h_pt=page_h_pt,
        scale=scale,
        logical_regions=logical,
        unassigned=unassigned,
    )
    overlay_path = out_dir / "overlay_assigned.png"
    overlay.save(overlay_path)

    # 另存 layout vis
    layout_vis = page_img.copy()
    draw = ImageDraw.Draw(layout_vis)
    for det in detections:
        name = str(det.get("class_name") or "")
        x0, y0, x1, y1 = det["xyxy"]
        color = (220, 53, 69) if name == "table" else (
            (255, 140, 0) if name == "note" else (46, 134, 222)
        )
        draw.rectangle([x0, y0, x1, y1], outline=color, width=3)
        draw.text((x0 + 2, y0 + 2), f"{name} {det.get('confidence', 0):.2f}", fill=color)
    layout_vis.save(out_dir / "layout_vis.png")

    assignment = {
        "page_index": page_index,
        "page_size": {"width": page_w_pt, "height": page_h_pt},
        "raster": {
            "width_px": page_w_px,
            "height_px": page_h_px,
            "scale": scale,
            "dpi_effective": round(scale * 72, 1),
        },
        "tolerance_pt": tolerance_pt,
        "region_count": len(logical),
        "empty_layout_regions": len(empty_regions),
        "cell_total": len(cells),
        "assigned_count": sum(r["cell_count"] for r in logical),
        "unassigned_count": len(unassigned),
        "regions": [
            {
                "region_index": r["region_index"],
                "region_type": r["region_type"],
                "layout_confidence": r["layout_confidence"],
                "layout_pdf_rect": r["layout_pdf_rect"],
                "pdf_rect": r["pdf_rect"],
                "cell_count": r["cell_count"],
                "orig_table_indices": r["orig_table_indices"],
                "cell_ids": [c["id"] for c in r["cells"]],
                "dwg_orig_ids": [c["dwg_orig_id"] for c in r["cells"]],
            }
            for r in logical
        ],
        "empty_regions": [
            {
                "layout_pdf_rect": r.get("layout_pdf_rect"),
                "layout_confidence": r.get("layout_confidence"),
            }
            for r in empty_regions
        ],
        "unassigned": [
            {
                "id": c.get("dwg_orig_id") or c["id"],
                "text": c.get("text"),
                "pdf_rect": c.get("pdf_rect"),
                "orig_table_index": c.get("orig_table_index"),
            }
            for c in unassigned
        ],
    }
    _write_json(out_dir / "assignment.json", assignment)

    # viz_meta 供 UI 高亮：逻辑表框 + 归属后单元格（含 region_index 着色键）
    table_bounds = [
        {
            "index": r["region_index"],
            "table_index": r["region_index"],
            "region_index": r["region_index"],
            "page_index": page_index,
            "pdf_rect": r["pdf_rect"],
            "layout_pdf_rect": r["layout_pdf_rect"],
            "cell_count": r["cell_count"],
            "orig_table_indices": r["orig_table_indices"],
        }
        for r in logical
    ]
    cell_bounds = []
    for r in logical:
        for c in r["cells"]:
            cell_bounds.append({
                "table_index": r["region_index"],
                "region_index": r["region_index"],
                "cell_index": c["cell_index"],
                "id": c["id"],
                "dwg_orig_id": c["dwg_orig_id"],
                "page_index": page_index,
                "text": c.get("text", ""),
                "text_preview": c.get("text_preview", ""),
                "font": c.get("font"),
                "font_size": c.get("font_size"),
                "font_color": c.get("font_color"),
                "pdf_rect": c["pdf_rect"],
            })
            if c.get("text_runs"):
                cell_bounds[-1]["text_runs"] = list(c.get("text_runs") or [])
                if c.get("text_runs_mixed") is not None:
                    cell_bounds[-1]["text_runs_mixed"] = c.get("text_runs_mixed")
    for c in unassigned:
        cell_bounds.append({
            "table_index": -1,
            "region_index": -1,
            "cell_index": c.get("orig_cell_index"),
            "id": c.get("dwg_orig_id") or c["id"],
            "dwg_orig_id": c.get("dwg_orig_id") or c["id"],
            "page_index": page_index,
            "text": c.get("text", ""),
            "text_preview": c.get("text_preview", ""),
            "font": c.get("font"),
            "font_size": c.get("font_size"),
            "font_color": c.get("font_color"),
            "pdf_rect": c["pdf_rect"],
            "unassigned": True,
        })
        if c.get("text_runs"):
            cell_bounds[-1]["text_runs"] = list(c.get("text_runs") or [])
            if c.get("text_runs_mixed") is not None:
                cell_bounds[-1]["text_runs_mixed"] = c.get("text_runs_mixed")

    return {
        "page_index": page_index,
        "page_w": page_w_pt,
        "page_h": page_h_pt,
        "scale": scale,
        "output_px": [page_w_px, page_h_px],
        "overlay_assigned": str(overlay_path.resolve()),
        "layout_vis": str((out_dir / "layout_vis.png").resolve()),
        "assignment_path": str((out_dir / "assignment.json").resolve()),
        "assignment": assignment,
        "logical_regions": logical,
        "unassigned": unassigned,
        "viz_meta": {
            "assigned": {
                "page_index": page_index,
                "page_w": page_w_pt,
                "page_h": page_h_pt,
                "output_px": [page_w_px, page_h_px],
                "table_bounds": table_bounds,
                "cell_bounds": cell_bounds,
            },
        },
    }


def assign_document(
    pdf_path: Path,
    json_path: Path,
    out_root: Path,
    *,
    weights: Path | None = None,
    dpi: int = LAYOUT_RASTER_DPI,
    tolerance_pt: float | None = None,
    min_overlap: float | None = None,
) -> dict[str, Any]:
    raw = load_dwg_json(json_path)
    if not is_dwg_pages_format(raw):
        raise ValueError("不是 DWG pages 格式 JSON")
    doc = normalize_dwg_document(raw)
    from pipeline_shared.ai_model_client import default_layout_api

    layout_api = default_layout_api()

    pdf = fitz.open(pdf_path)
    page_count = pdf.page_count
    pdf.close()

    pages_out: list[dict[str, Any]] = []
    for page in doc.get("pages") or []:
        pi = int(page["page_index"])
        if pi >= page_count:
            continue
        page_dir = out_root / f"page_{pi:03d}"
        pages_out.append(
            assign_page(
                pdf_path,
                doc,
                pi,
                page_dir,
                layout_api=layout_api,
                dpi=dpi,
                tolerance_pt=tolerance_pt,
                min_overlap=min_overlap,
            )
        )

    return {
        "stem": json_path.stem,
        "pdf": str(pdf_path.resolve()),
        "json": str(json_path.resolve()),
        "weights": str(weights) if weights else "",
        "page_count": len(pages_out),
        "pages": pages_out,
    }
