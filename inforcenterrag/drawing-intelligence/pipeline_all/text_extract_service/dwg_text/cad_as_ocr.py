"""CAD text.json → text_coord Stage3 OCR 行（平替 PaddleOCR）。

坐标约定：
- CAD ``bbox_pdf``：PDF pt，左下原点、Y 向上
- text_coord ``page_xyxy`` / ``box_page``：页像素，左上原点、Y 向下
- ``box_page_norm``：页宽高千分比 ``[0, 1000]``（与 ``layout_ocr_vlm_pipeline`` /
  前端 ``normBoxToPixel`` 一致；**不要**写成 0~1，否则定位会缩到左上角）

另：将 CAD 字体/字号/颜色写入 OCR 行，并在 merged 后回绑到四块字段，
供审图前端展示（对齐旧 dwg-text ``enrich_title_block``）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import fitz

from text_extract_service.dwg_text.cell_enrich import cell_style_snapshot
from text_extract_service.dwg_text.table_io import load_dwg_json, normalize_dwg_document

# cell 与 crop 的面积交叠 / cell 面积；过低则丢弃
_MIN_CELL_OVERLAP = 0.25


def pdf_page_size_pt(pdf_path: str | Path, page_index_0: int = 0) -> Tuple[float, float]:
    """读取 PDF 单页宽高（pt）。"""
    doc = fitz.open(str(pdf_path))
    try:
        rect = doc[page_index_0].rect
        return float(rect.width), float(rect.height)
    finally:
        doc.close()


def load_normalized_page_cells(
    text_json_path: str | Path,
    *,
    page_index_0: int = 0,
) -> List[dict[str, Any]]:
    """加载并归一化指定页的全部 CAD cells。"""
    raw = load_dwg_json(Path(text_json_path))
    doc = normalize_dwg_document(raw)
    pages = list(doc.get("pages") or [])
    if not pages:
        return []
    # 优先按 page_index 匹配；否则按顺序
    page = None
    for p in pages:
        if int(p.get("page_index") or 0) == int(page_index_0):
            page = p
            break
    if page is None and 0 <= page_index_0 < len(pages):
        page = pages[page_index_0]
    if page is None:
        return []
    cells: List[dict[str, Any]] = []
    for table in page.get("tables") or []:
        for c in table.get("cells") or []:
            if isinstance(c, dict):
                cells.append(c)
    # 兼容已扁平但未进 tables 的结构
    if not cells:
        for c in page.get("cells") or []:
            if isinstance(c, dict):
                cells.append(c)
    return cells


def pdf_bbox_to_page_px(
    bbox_pdf: Sequence[float],
    *,
    page_h_pt: float,
    scale_x: float,
    scale_y: float,
) -> List[float]:
    """PDF pt bbox → 页像素 xyxy（左上原点）。"""
    xmin, ymin, xmax, ymax = (float(v) for v in bbox_pdf[:4])
    x1 = min(xmin, xmax) * scale_x
    x2 = max(xmin, xmax) * scale_x
    y1 = (page_h_pt - max(ymin, ymax)) * scale_y
    y2 = (page_h_pt - min(ymin, ymax)) * scale_y
    return [x1, y1, x2, y2]


def _box_area(b: Sequence[float]) -> float:
    return max(0.0, float(b[2]) - float(b[0])) * max(0.0, float(b[3]) - float(b[1]))


def _intersect(a: Sequence[float], b: Sequence[float]) -> Optional[List[float]]:
    x1 = max(float(a[0]), float(b[0]))
    y1 = max(float(a[1]), float(b[1]))
    x2 = min(float(a[2]), float(b[2]))
    y2 = min(float(a[3]), float(b[3]))
    if x2 <= x1 or y2 <= y1:
        return None
    return [x1, y1, x2, y2]


def _norm_box_page_pixel(
    box_page: Optional[Sequence[float]], page_w: int, page_h: int
) -> Optional[List[float]]:
    """页像素 xyxy → 千分比 box_page_norm（与 PaddleOCR 路径同尺度）。"""
    if not box_page or page_w <= 0 or page_h <= 0:
        return None
    x1, y1, x2, y2 = (float(v) for v in box_page[:4])
    return [
        round(x1 / page_w * 1000.0, 2),
        round(y1 / page_h * 1000.0, 2),
        round(x2 / page_w * 1000.0, 2),
        round(y2 / page_h * 1000.0, 2),
    ]


def cells_to_ocr_payload_for_crop(
    cells: Sequence[dict[str, Any]],
    crop_meta: Dict[str, Any],
    *,
    page_h_pt: float,
    scale_x: float,
    scale_y: float,
    min_overlap: float = _MIN_CELL_OVERLAP,
) -> Dict[str, Any]:
    """将落在某 crop 内的 CAD cells 转成 Stage3 OCR JSON。"""
    page_xyxy = crop_meta.get("page_xyxy") or [0, 0, 0, 0]
    px0, py0, px1, py1 = (float(v) for v in page_xyxy[:4])
    crop_box = [px0, py0, px1, py1]
    page_w = int(crop_meta.get("page_width") or 0)
    page_h = int(crop_meta.get("page_height") or 0)

    lines: List[Dict[str, Any]] = []
    idx = 0
    for cell in cells:
        text = str(cell.get("text") or "").replace("\x00", "").strip()
        if not text:
            continue
        bb = cell.get("bbox_pdf") or cell.get("bbox") or cell.get("pdf_rect")
        if not isinstance(bb, (list, tuple)) or len(bb) < 4:
            continue
        box_page = pdf_bbox_to_page_px(
            bb, page_h_pt=page_h_pt, scale_x=scale_x, scale_y=scale_y
        )
        inter = _intersect(box_page, crop_box)
        if inter is None:
            continue
        cell_area = _box_area(box_page)
        if cell_area <= 0:
            continue
        if _box_area(inter) / cell_area < min_overlap:
            continue
        # 裁到 crop 内再转 crop 局部坐标
        box_crop = [
            inter[0] - px0,
            inter[1] - py0,
            inter[2] - px0,
            inter[3] - py0,
        ]
        style = cell_style_snapshot(cell, cell_id=str(cell.get("cell_index") if cell.get("cell_index") is not None else idx))
        line: Dict[str, Any] = {
            "index": idx,
            "text": text,
            "score": 1.0,
            "box_crop": box_crop,
            "box_page": inter,
            "box_page_norm": _norm_box_page_pixel(inter, page_w, page_h),
            "cad_cell_index": cell.get("cell_index"),
        }
        for k in ("font", "font_size", "font_color", "text_runs", "text_runs_mixed"):
            if style.get(k) is not None:
                line[k] = style[k]
        lines.append(line)
        idx += 1

    return {
        "crop_id": crop_meta.get("crop_id"),
        "region_type": crop_meta.get("region_type"),
        "ocr_engine": "CAD",
        "line_count": len(lines),
        "lines": lines,
        "raw_keys": ["cad_text_json"],
    }


def _line_style(ln: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"text": str(ln.get("text") or "")}
    for k in ("font", "font_size", "font_color", "text_runs", "text_runs_mixed"):
        if ln.get(k) is not None:
            out[k] = ln[k]
    return out


def _norm_text(s: str) -> str:
    """忽略空白/换行，便于「第张」对齐 CAD「第      张」、公司名跨行等。"""
    return "".join(ch for ch in str(s or "").replace("\r", "").replace("\n", "") if not ch.isspace())


def _find_line_by_text(text: str, lines: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    t = (text or "").strip()
    if not t:
        return None
    exact = [ln for ln in lines if str(ln.get("text") or "").strip() == t]
    if exact:
        return exact[0]
    nt = _norm_text(t)
    if not nt:
        return None
    norm_hits = [ln for ln in lines if _norm_text(str(ln.get("text") or "")) == nt]
    if norm_hits:
        return norm_hits[0]
    # 宽松：归一化后互相包含（公司名 OCR 截断等）
    loose = [
        ln
        for ln in lines
        if (n := _norm_text(str(ln.get("text") or ""))) and (nt in n or n in nt)
    ]
    return loose[0] if loose else None


def _apply_style_side(row: Dict[str, Any], side: str, style: Dict[str, Any]) -> None:
    """side: label | value | ''（行级）。"""
    prefix = f"{side}_" if side else ""
    if style.get("font") is not None:
        row[f"{prefix}font"] = style["font"]
    if style.get("font_size") is not None:
        row[f"{prefix}font_size"] = style["font_size"]
    if style.get("font_color") is not None:
        row[f"{prefix}font_color"] = style["font_color"]
    if style.get("text_runs"):
        if side:
            row[f"{side}_text_runs"] = style["text_runs"]
            if style.get("text_runs_mixed") is not None:
                row[f"{side}_text_runs_mixed"] = style["text_runs_mixed"]
            # 前端也读 label_cell_styles[0].text_runs
            row[f"{side}_cell_styles"] = [
                {
                    "text": style.get("text") or "",
                    "font": style.get("font"),
                    "font_size": style.get("font_size"),
                    "font_color": style.get("font_color"),
                    "text_runs": style.get("text_runs"),
                    "text_runs_mixed": style.get("text_runs_mixed"),
                }
            ]
        else:
            row["text_runs"] = style["text_runs"]
            if style.get("text_runs_mixed") is not None:
                row["text_runs_mixed"] = style["text_runs_mixed"]


def enrich_kv_row_fonts_from_ocr_lines(row: Dict[str, Any], lines: Sequence[Dict[str, Any]]) -> None:
    """标题栏/附加栏：按 ocr_line_indices 或原文匹配回绑 CAD 字体。"""
    if not isinstance(row, dict) or not lines:
        return
    by_idx: Dict[int, Dict[str, Any]] = {}
    for ln in lines:
        try:
            by_idx[int(ln["index"])] = ln
        except (KeyError, TypeError, ValueError):
            continue

    indices = row.get("ocr_line_indices")
    indexed: List[Dict[str, Any]] = []
    if isinstance(indices, list):
        for i in indices:
            try:
                ln = by_idx.get(int(i))
            except (TypeError, ValueError):
                ln = None
            if ln:
                indexed.append(ln)

    label = str(row.get("label") or "").strip()
    value = str(row.get("value") or "").strip()
    label_ln = _find_line_by_text(label, lines) if label else None
    value_ln = _find_line_by_text(value, lines) if value else None

    # 有 ocr_line_indices 但原文对不齐（空格/VLM 改写）时：按「只有 label / 只有 value」挂到对应侧
    # 前端标题栏读的是 label_font / value_font，仅写行级 font* 会看起来像「没字体」
    if label_ln is None and value_ln is None and indexed:
        styles = [_line_style(ln) for ln in indexed]
        row["cell_styles"] = styles
        first = styles[0]
        if label and not value:
            _apply_style_side(row, "label", first)
        elif value and not label:
            _apply_style_side(row, "value", first)
        else:
            # 双边都有文案但都匹配不上：仍写行级，并各侧兜底同一套
            _apply_style_side(row, "label", first)
            _apply_style_side(row, "value", first)
        _apply_style_side(row, "", first)
        return

    if label_ln is not None:
        _apply_style_side(row, "label", _line_style(label_ln))
    if value_ln is not None:
        _apply_style_side(row, "value", _line_style(value_ln))

    # 标签/值样式一致时再填行级 font*（前端兜底）
    if (
        row.get("label_font") is not None
        and row.get("label_font") == row.get("value_font")
        and row.get("label_font_size") == row.get("value_font_size")
        and row.get("label_font_color") == row.get("value_font_color")
    ):
        _apply_style_side(
            row,
            "",
            {
                "font": row.get("label_font"),
                "font_size": row.get("label_font_size"),
                "font_color": row.get("label_font_color"),
            },
        )
    elif value_ln is not None and label_ln is None:
        _apply_style_side(row, "", _line_style(value_ln))
    elif label_ln is not None and value_ln is None:
        _apply_style_side(row, "", _line_style(label_ln))

    # 审核侧 style 摘要
    audit: Dict[str, Any] = {}
    for src_f, src_s, src_c in (
        ("value_font", "value_font_size", "value_font_color"),
        ("font", "font_size", "font_color"),
        ("label_font", "label_font_size", "label_font_color"),
    ):
        if row.get(src_f) is not None or row.get(src_s) is not None or row.get(src_c) is not None:
            if row.get(src_f) is not None:
                audit["font"] = row[src_f]
            if row.get(src_s) is not None:
                audit["font_size"] = row[src_s]
            if row.get(src_c) is not None:
                audit["color"] = row[src_c]
            break
    if audit:
        row["style"] = audit


def enrich_generic_row_fonts_from_ocr_lines(row: Dict[str, Any], lines: Sequence[Dict[str, Any]]) -> None:
    """明细/变更/技术要求：行级或 cell_styles。"""
    if not isinstance(row, dict) or not lines:
        return
    by_idx: Dict[int, Dict[str, Any]] = {}
    for ln in lines:
        try:
            by_idx[int(ln["index"])] = ln
        except (KeyError, TypeError, ValueError):
            continue

    indexed: List[Dict[str, Any]] = []
    indices = row.get("ocr_line_indices")
    if isinstance(indices, list):
        for i in indices:
            try:
                ln = by_idx.get(int(i))
            except (TypeError, ValueError):
                ln = None
            if ln:
                indexed.append(ln)

    # 按业务列值匹配 → cell_styles
    cell_styles: List[Dict[str, Any]] = []
    skip = {
        "ocr_line_indices",
        "box_page_norm",
        "_source_crop",
        "_header_only",
        "_headers",
        "font",
        "font_size",
        "font_color",
        "cell_styles",
        "style",
        "text",
        "text_runs",
        "text_runs_mixed",
    }
    for k, v in list(row.items()):
        if k in skip or v is None:
            continue
        if isinstance(v, (list, dict)):
            continue
        s = str(v).strip()
        if not s:
            continue
        ln = _find_line_by_text(s, lines)
        if ln is None:
            continue
        st = _line_style(ln)
        st["text"] = s
        st["column"] = k
        cell_styles.append(st)

    if not cell_styles and indexed:
        cell_styles = [_line_style(ln) for ln in indexed]

    # 技术要求：text 字段
    if not cell_styles and row.get("text"):
        ln = _find_line_by_text(str(row.get("text") or ""), lines)
        if ln is not None:
            cell_styles = [_line_style(ln)]

    if not cell_styles:
        return
    row["cell_styles"] = cell_styles
    first = cell_styles[0]
    _apply_style_side(row, "", first)


def enrich_merged_fonts_from_cad_ocr(
    merged: Dict[str, Any],
    ocr_payloads: Dict[str, Any],
) -> bool:
    """若 OCR 来自 CAD，把字体字号颜色回写进 merged 四块。返回是否写入过。"""
    if not isinstance(merged, dict) or not ocr_payloads:
        return False
    cad_any = any(
        isinstance(p, dict) and str(p.get("ocr_engine") or "").upper() == "CAD"
        for p in ocr_payloads.values()
    )
    if not cad_any:
        return False

    changed = False

    def _lines_for_row(row: Dict[str, Any]) -> List[Dict[str, Any]]:
        crop = str(row.get("_source_crop") or "")
        payload = ocr_payloads.get(crop) if crop else None
        if not isinstance(payload, dict):
            # 单 crop 兜底：用唯一 CAD payload
            cads = [p for p in ocr_payloads.values() if isinstance(p, dict) and str(p.get("ocr_engine") or "").upper() == "CAD"]
            payload = cads[0] if len(cads) == 1 else {}
        return list(payload.get("lines") or [])

    for key in ("title_block", "additional_block"):
        rows = merged.get(key) or []
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            enrich_kv_row_fonts_from_ocr_lines(row, _lines_for_row(row))
            changed = True

    for key in ("bom", "revisions"):
        rows = merged.get(key) or []
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            enrich_generic_row_fonts_from_ocr_lines(row, _lines_for_row(row))
            changed = True

    tech = merged.get("technical_requirements")
    if isinstance(tech, list):
        for row in tech:
            if isinstance(row, dict):
                enrich_generic_row_fonts_from_ocr_lines(row, _lines_for_row(row))
                changed = True
            elif isinstance(row, str) and row.strip():
                pass

    return changed


def make_cad_ocr_fn(
    text_json_path: str | Path,
    pdf_path: str | Path,
    *,
    page_index_0: int = 0,
    page_w_px: int,
    page_h_px: int,
) -> Callable[[Path, Dict[str, Any]], Dict[str, Any]]:
    """构造 ``(crop_path, crop_meta) -> ocr_payload``，供 process_one_page 注入。"""
    page_w_pt, page_h_pt = pdf_page_size_pt(pdf_path, page_index_0)
    if page_w_pt <= 0 or page_h_pt <= 0:
        raise ValueError(f"无效 PDF 页尺寸: {pdf_path} page={page_index_0}")
    scale_x = float(page_w_px) / page_w_pt
    scale_y = float(page_h_px) / page_h_pt
    cells = load_normalized_page_cells(text_json_path, page_index_0=page_index_0)

    def _fn(_crop_path: Path, crop_meta: Dict[str, Any]) -> Dict[str, Any]:
        return cells_to_ocr_payload_for_crop(
            cells,
            crop_meta,
            page_h_pt=page_h_pt,
            scale_x=scale_x,
            scale_y=scale_y,
        )

    return _fn
