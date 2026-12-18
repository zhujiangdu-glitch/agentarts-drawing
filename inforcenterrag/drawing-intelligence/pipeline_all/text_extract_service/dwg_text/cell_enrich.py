#!/usr/bin/env python3
"""PRT 表格结构化抽取：mask 切图 + 规则/VLM → merged.json。

流程：
  1. 读取 table_vlm_classify.json 与各 Table.json
  2. 每表裁切 → 内缩置白 → 标注 [id]文本，保存中间产物
  3. 标题栏：masked 图 + cell JSON → VLM 配对 label/value
  4. 明细表 / 变更栏：按合并行列号规则聚合
  5. 汇总 final/merged.json（schema 对齐 003 流水线，用 cell_ids 替代 ocr_line_indices）

直接运行：python structure_prt_tables.py
"""

from __future__ import annotations

import base64
import json
import os
import re
import sys
from io import BytesIO
from pathlib import Path
from typing import Any

import fitz
import requests
from PIL import Image, ImageDraw

from text_extract_service.dwg_text.vlm_utils import crop_table_from_page, parse_json_from_vlm

INPUT_FOLDER = Path(__file__).resolve().parent
OUTPUT_DPI = 150
MAX_OUTPUT_PIXELS = 14000

# ── 路径与开关 ─────────────────────────────────────────────────
OUTPUT_DIR = INPUT_FOLDER / "_struct_out"
CLASSIFY_PATH = INPUT_FOLDER / "_viz_out" / "table_vlm_classify.json"

# 仅处理指定图号（None = 全部）
ONLY_JSON_STEM: str | None = None

# mask / 裁切
MASK_SHRINK_PT = 0.5
MASK_SHRINK_RATIO = 0.08
CROP_PADDING_PT = 2.0
CELL_MIN_BBOX_PT = 0.5
SKIP_EMPTY_TEXT_FOR_MASK = True
# 重填文本标注
MASK_LABEL_SHORT_ID = True
MASK_LABEL_MAX_FONT = 14
MASK_LABEL_PADDING_PX = 1

# 中间产物
SAVE_CROP = True
SAVE_WHITEN = True
SAVE_MASKED = True
SAVE_CELLS_JSON = True
SAVE_VLM_RAW = True
SAVE_TABLE_RESULT = True

# VLM（标题栏）
RUN_VLM_TITLE = True
VLM_TIMEOUT = 180
MAX_CELLS_IN_PROMPT = 500

# 规则表头
BOM_HEADER_KEYWORDS = ("序号", "件号", "物料", "数量", "材料", "PART", "NO.")
CHANGE_HEADER_ROW = 0

TITLE_VLM_PROMPT = (
    "你是工程图纸标题栏结构化助手。\n"
    "附图：原文字已内缩置白，格内标注 [cell_id]原文，便于对照布局。\n"
    "附加 JSON 为各 cell 真值文本（id 与图上 [id] 一致）。\n\n"
    "任务：输出 title_block 数组，每项包含：\n"
    '  - label：字段名（可为 null）\n'
    '  - value：字段值（可为 null）\n'
    '  - cell_ids：涉及的 cell id（与图上 [n] 一致，n 为格序号）\n\n'
    "规则：\n"
    "  - 依据表格布局判断 label↔value 配对；无法判断时 label 或 value 置 null，仍输出该条。\n"
    "  - 不得输出坐标；禁止翻译，保持原图语言。\n"
    "  - 略过纯装饰/法律声明长句（如「不得手工更改」）除非有明确字段含义。\n\n"
    "cells JSON（id, text）：\n{cells_json}\n\n"
    '只返回 JSON：{{"title_block":[{{"label":"...","value":"...","cell_ids":["3"]}}]}}'
)
# ─────────────────────────────────────────────────────────────


def _vlm_config() -> tuple[str, str, str]:
    try:
        from text_extract_service.pipeline.vlm_runtime import get_vlm_endpoint

        api_base, model_name, token = get_vlm_endpoint()
        if api_base and model_name and token:
            return api_base, model_name, token
    except Exception:
        pass
    api_base = os.environ.get("VLM_API_BASE_URL", "http://ai.hoteamsoft.com:8801/v1").rstrip("/")
    model_name = os.environ.get("VLM_MODEL_NAME", "Qwen3.5-35B-A3B")
    raw_key = (
        os.environ.get("VLM_API_TOKEN")
        or os.environ.get("VLM_API_KEY")
        or "Bearer sk-wy16XoNFyYTWYMN8g0Pxwvi7R58uirdARYroXFBls3giq0GN"
    )
    token = raw_key if raw_key.lower().startswith("bearer ") else f"Bearer {raw_key}"
    return api_base, model_name, token


def _log(msg: str) -> None:
    print(msg, flush=True)


def _write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def _image_to_data_uri(img: Image.Image) -> str:
    buf = BytesIO()
    img.save(buf, format="PNG")
    return f"data:image/png;base64,{base64.b64encode(buf.getvalue()).decode('utf-8')}"


def _cell_id(table_index: int, cell_index: int) -> str:
    return f"{table_index}_{cell_index}"


def _parse_id(cid: str) -> tuple[int, int] | None:
    m = re.match(r"^(\d+)_(\d+)$", str(cid).strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def _cell_row_col(cell: dict) -> tuple[int, int]:
    props = cell.get("表格框属性") or {}
    return int(props.get("合并起始行号", 0)), int(props.get("合并起始列号", 0))


def _cell_text(cell: dict) -> str:
    return str((cell.get("表格框属性") or {}).get("文本内容") or "")


def _header_key(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\n", " ").strip())


def collect_table_cells(block: dict, table_index: int) -> list[dict]:
    out: list[dict] = []
    for _sheet, cells in (block.get("Tables") or {}).items():
        for cell_index, cell in enumerate(cells):
            bbox = cell_bbox_pdf_pt(cell)
            if bbox is None:
                continue
            row, col = _cell_row_col(cell)
            text = _cell_text(cell)
            cid = _cell_id(table_index, cell_index)
            out.append({
                "id": cid,
                "table_index": table_index,
                "cell_index": cell_index,
                "row": row,
                "col": col,
                "text": text,
                "text_preview": text.replace("\n", " ")[:80],
                "font": cell.get("字体"),
                "font_size": cell.get("字号"),
                "bbox_pdf": list(bbox),
            })
    return out


def _inset_bbox_px(
    x0: float, y0: float, x1: float, y1: float,
    scale: float,
    *,
    shrink_pt: float | None = None,
    shrink_ratio: float | None = None,
) -> tuple[int, int, int, int]:
    w = x1 - x0
    h = y1 - y0
    spt = MASK_SHRINK_PT if shrink_pt is None else shrink_pt
    sratio = MASK_SHRINK_RATIO if shrink_ratio is None else shrink_ratio
    shrink = max(spt * scale, min(w, h) * sratio)
    if shrink * 2 >= min(w, h):
        shrink = min(w, h) * 0.15
    return (
        int(x0 + shrink),
        int(y0 + shrink),
        int(x1 - shrink),
        int(y1 - shrink),
    )


def pdf_bbox_to_crop_px(
    bbox: tuple[float, float, float, float],
    crop_bounds: tuple[float, float, float, float],
    page_h: float,
    scale: float,
) -> tuple[float, float, float, float] | None:
    xmin, ymin, xmax, ymax = bbox
    cx0, cy0, cx1, cy1 = crop_bounds
    left = (xmin - cx0) * scale
    right = (xmax - cx0) * scale
    top = (cy1 - ymax) * scale
    bottom = (cy1 - ymin) * scale
    if right <= left or bottom <= top:
        return None
    return left, top, right, bottom


def crop_bounds_with_padding(bounds: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    xmin, ymin, xmax, ymax = bounds
    return (
        xmin - CROP_PADDING_PT,
        ymin - CROP_PADDING_PT,
        xmax + CROP_PADDING_PT,
        ymax + CROP_PADDING_PT,
    )


def build_whiten_image(
    crop_img: Image.Image,
    cells: list[dict],
    crop_bounds: tuple[float, float, float, float],
    *,
    page_h: float,
    scale: float,
    shrink_pt: float | None = None,
    shrink_ratio: float | None = None,
) -> Image.Image:
    img = crop_img.copy()
    draw = ImageDraw.Draw(img)
    for cell in cells:
        if SKIP_EMPTY_TEXT_FOR_MASK and not cell["text"].strip():
            continue
        box = pdf_bbox_to_crop_px(tuple(cell["bbox_pdf"]), crop_bounds, page_h, scale)
        if not box:
            continue
        x0, y0, x1, y1 = box
        ix0, iy0, ix1, iy1 = _inset_bbox_px(
            x0, y0, x1, y1, scale, shrink_pt=shrink_pt, shrink_ratio=shrink_ratio,
        )
        if ix1 <= ix0 or iy1 <= iy0:
            continue
        draw.rectangle([ix0, iy0, ix1, iy1], fill=(255, 255, 255))
        cell["box_crop"] = [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)]
        cell["box_crop_inset"] = [ix0, iy0, ix1, iy1]
    return img


def cell_label_id(cell: dict, *, short_id: bool = True) -> str:
    if short_id:
        return str(cell.get("cell_index", cell["id"].split("_")[-1]))
    return str(cell["id"])


def normalize_cell_ids(cell_ids: list[Any], table_index: int) -> list[str]:
    out: list[str] = []
    for cid in cell_ids or []:
        s = str(cid).strip()
        if not s:
            continue
        if "_" in s:
            out.append(s)
        else:
            out.append(f"{table_index}_{s}")
    return out


def format_mask_label(cell: dict, *, short_id: bool = True) -> str:
    cid = cell_label_id(cell, short_id=short_id)
    text = re.sub(r"\s+", " ", cell["text"].replace("\n", " ")).strip()
    return f"[{cid}]{text}"


def reprocess_table_mask(
    table_dir: Path,
    *,
    shrink_pt: float = MASK_SHRINK_PT,
    shrink_ratio: float = MASK_SHRINK_RATIO,
    label_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """按新的内缩参数重新生成 whiten / masked 图，并更新 cells.json。"""
    cells_path = table_dir / "cells.json"
    crop_path = table_dir / "crop.png"
    if not cells_path.is_file() or not crop_path.is_file():
        raise FileNotFoundError(f"缺少 cells.json 或 crop.png: {table_dir}")

    lp = {
        "short_id": MASK_LABEL_SHORT_ID,
        "max_font_size": MASK_LABEL_MAX_FONT,
        "padding_px": MASK_LABEL_PADDING_PX,
    }
    if label_params:
        lp.update(label_params)

    payload = json.loads(cells_path.read_text(encoding="utf-8"))
    cells = json.loads(json.dumps(payload.get("cells") or []))
    for c in cells:
        c.pop("box_crop", None)
        c.pop("box_crop_inset", None)

    crop_bounds = tuple(payload["crop_bounds_pdf"])
    scale = float(payload["scale"])
    crop_img = Image.open(crop_path).convert("RGB")

    whiten = build_whiten_image(
        crop_img, cells, crop_bounds, page_h=0, scale=scale,
        shrink_pt=shrink_pt, shrink_ratio=shrink_ratio,
    )
    whiten.save(table_dir / "whiten.png")
    masked = build_masked_image(whiten, cells, **lp)
    masked.save(table_dir / "masked.png")

    payload["cells"] = cells
    payload["mask_params"] = {"shrink_pt": shrink_pt, "shrink_ratio": shrink_ratio}
    payload["mask_label_params"] = lp
    _write_json(cells_path, payload)

    return {
        "whiten": str((table_dir / "whiten.png").resolve()),
        "masked": str((table_dir / "masked.png").resolve()),
        "cells": cells,
        "mask_params": payload["mask_params"],
        "mask_label_params": lp,
    }


def reprocess_table_masked(
    table_dir: Path,
    *,
    label_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """仅按标注参数重新生成 masked 图（基于现有 whiten.png）。"""
    cells_path = table_dir / "cells.json"
    whiten_path = table_dir / "whiten.png"
    if not cells_path.is_file() or not whiten_path.is_file():
        raise FileNotFoundError(f"缺少 cells.json 或 whiten.png: {table_dir}")

    payload = json.loads(cells_path.read_text(encoding="utf-8"))
    cells = payload.get("cells") or []
    lp = dict(payload.get("mask_label_params") or {
        "short_id": MASK_LABEL_SHORT_ID,
        "max_font_size": MASK_LABEL_MAX_FONT,
        "padding_px": MASK_LABEL_PADDING_PX,
    })
    if label_params:
        lp.update(label_params)

    whiten = Image.open(whiten_path).convert("RGB")
    masked = build_masked_image(whiten, cells, **lp)
    masked.save(table_dir / "masked.png")
    payload["mask_label_params"] = lp
    _write_json(cells_path, payload)

    return {
        "masked": str((table_dir / "masked.png").resolve()),
        "cells": cells,
        "mask_label_params": lp,
        "mask_params": payload.get("mask_params"),
    }


def _fitz_text_in_rect(
    page: fitz.Page,
    rect: fitz.Rect,
    text: str,
    *,
    max_font_size: int = MASK_LABEL_MAX_FONT,
    padding_px: int = MASK_LABEL_PADDING_PX,
    color=(0.08, 0.08, 0.75),
) -> None:
    # DWG 小格常见高度仅 3～9px：padding 过大时会直接跳过，字号滑条看起来「无效」
    pad = int(padding_px)
    if rect.width < 8 or rect.height < 8:
        pad = min(pad, 0)
    elif rect.width < 16 or rect.height < 16:
        pad = min(pad, 1)

    inner = fitz.Rect(
        rect.x0 + pad,
        rect.y0 + pad,
        rect.x1 - pad,
        rect.y1 - pad,
    )
    if inner.width < 2 or inner.height < 2:
        return

    display = re.sub(r"\s+", " ", (text or "").strip())
    if not display:
        return

    # 字号滑条作为上限；格高为硬顶（不再额外 *0.85，避免微调无感）
    hard_cap = max(3, int(inner.height))
    max_fs = min(int(max_font_size), hard_cap)
    min_fs = 3

    for fs in range(max_fs, min_fs - 1, -1):
        rc = page.insert_textbox(
            inner,
            display,
            fontname="china-s",
            fontsize=fs,
            color=color,
            align=fitz.TEXT_ALIGN_LEFT,
        )
        if rc >= 0:
            return
        page.draw_rect(inner, color=(1, 1, 1), fill=(1, 1, 1))

    font = fitz.Font("china-s")
    fs = min_fs
    ell = "…"
    lo, hi = 0, len(display)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        cand = display[:mid] + (ell if mid < len(display) else "")
        if font.text_length(cand, fontsize=fs) <= inner.width - 1:
            lo = mid
        else:
            hi = mid - 1
    final = (display[:lo] + ell) if lo < len(display) else display[:lo]
    if final:
        page.insert_textbox(
            inner,
            final,
            fontname="china-s",
            fontsize=fs,
            color=color,
            align=fitz.TEXT_ALIGN_LEFT,
        )


def build_masked_image(
    whiten_img: Image.Image,
    cells: list[dict],
    *,
    short_id: bool = MASK_LABEL_SHORT_ID,
    max_font_size: int = MASK_LABEL_MAX_FONT,
    padding_px: int = MASK_LABEL_PADDING_PX,
) -> Image.Image:
    w, h = whiten_img.size
    doc = fitz.open()
    page = doc.new_page(width=w, height=h)
    buf = BytesIO()
    whiten_img.save(buf, format="PNG")
    page.insert_image(page.rect, stream=buf.getvalue())

    for cell in cells:
        if SKIP_EMPTY_TEXT_FOR_MASK and not cell["text"].strip():
            continue
        inset = cell.get("box_crop_inset")
        if not inset:
            continue
        ix0, iy0, ix1, iy1 = inset
        label = format_mask_label(cell, short_id=short_id)
        _fitz_text_in_rect(
            page,
            fitz.Rect(ix0, iy0, ix1, iy1),
            label,
            max_font_size=max_font_size,
            padding_px=padding_px,
        )

    pix = page.get_pixmap(alpha=False)
    doc.close()
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def norm_box_page_pdf(
    bbox: tuple[float, float, float, float],
    page_w: float,
    page_h: float,
) -> list[float]:
    xmin, ymin, xmax, ymax = bbox
    return [
        round(xmin / page_w * 1000, 2),
        round((page_h - ymax) / page_h * 1000, 2),
        round(xmax / page_w * 1000, 2),
        round((page_h - ymin) / page_h * 1000, 2),
    ]


def merge_norm_boxes(boxes: list[list[float]]) -> list[float] | None:
    if not boxes:
        return None
    return [
        round(min(b[0] for b in boxes), 2),
        round(min(b[1] for b in boxes), 2),
        round(max(b[2] for b in boxes), 2),
        round(max(b[3] for b in boxes), 2),
    ]


def box_from_cell_ids(
    cell_ids: list[str],
    cells_by_id: dict[str, dict],
    page_w: float,
    page_h: float,
) -> list[float] | None:
    boxes: list[list[float]] = []
    for cid in cell_ids:
        cell = cells_by_id.get(cid)
        if not cell:
            continue
        bb = tuple(cell["bbox_pdf"])
        boxes.append(norm_box_page_pdf(bb, page_w, page_h))
    return merge_norm_boxes(boxes)


def fonts_for_row(row_cells: dict[str, dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for key, cell in row_cells.items():
        snap = cell_style_snapshot(cell, cell_id=str(cell.get("id") or ""))
        entry: dict[str, Any] = {
            "font": snap.get("font"),
            "font_size": snap.get("font_size"),
        }
        if snap.get("font_color") is not None:
            entry["font_color"] = snap.get("font_color")
        if snap.get("text_runs"):
            entry["text_runs"] = snap["text_runs"]
            entry["text_runs_mixed"] = snap.get("text_runs_mixed")
        out[key] = entry
    return out


def detect_bom_header_row(cells: list[dict]) -> int:
    by_row: dict[int, list[dict]] = {}
    for c in cells:
        by_row.setdefault(c["row"], []).append(c)
    if not by_row:
        return 0
    for row in sorted(by_row):
        joined = " ".join(c["text"] for c in by_row[row])
        if any(kw in joined for kw in BOM_HEADER_KEYWORDS):
            return row
    return min(by_row)


def _norm_field_text(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value).replace("\n", " ").strip())


def _cell_matches_field(cell_text: str, field_text: str) -> bool:
    if not field_text:
        return False
    ct = _norm_field_text(cell_text)
    ft = _norm_field_text(field_text)
    if not ct or not ft:
        return False
    if ct == ft or ft in ct or ct in ft:
        return True
    parts = [p.strip() for p in re.split(r"[/|]", ft) if p.strip()]
    return any(p in ct or ct in p for p in parts)


def _title_row_fonts(
    cell_ids: list[str],
    cells_by_id: dict[str, dict],
    label: Any,
    value: Any,
) -> dict[str, Any]:
    label_text = _norm_field_text(label)
    value_text = _norm_field_text(value)
    label_cells: list[dict] = []
    value_cells: list[dict] = []
    other_cells: list[dict] = []

    ordered = [cells_by_id[cid] for cid in cell_ids if cid in cells_by_id]
    for cell in ordered:
        text = cell.get("text", "")
        if value_text and _cell_matches_field(text, value_text):
            value_cells.append(cell)
        elif label_text and _cell_matches_field(text, label_text):
            label_cells.append(cell)
        else:
            other_cells.append(cell)

    if not label_cells and not value_cells and ordered:
        by_col = sorted(ordered, key=lambda x: (x.get("row", 0), x.get("col", 0)))
        if len(by_col) == 1:
            only = by_col[0]
            if value_text and not label_text:
                value_cells = [only]
            elif label_text:
                label_cells = [only]
            else:
                label_cells = [only]
        else:
            label_cells = [by_col[0]]
            value_cells = by_col[1:]

    for cell in other_cells:
        if not label_cells:
            label_cells.append(cell)
        elif not value_cells:
            value_cells.append(cell)
        else:
            value_cells.append(cell)

    def _pick_font(cells: list[dict]) -> tuple[Any, Any, Any]:
        if not cells:
            return None, None, None
        primary = cells[0]
        color = primary.get("font_color")
        if color is None and isinstance(primary.get("font"), dict):
            color = primary["font"].get("color")
        return primary.get("font"), primary.get("font_size"), color

    label_font, label_font_size, label_font_color = _pick_font(label_cells)
    value_font, value_font_size, value_font_color = _pick_font(value_cells)

    out: dict[str, Any] = {}
    if label_font is not None:
        out["label_font"] = label_font if not isinstance(label_font, dict) else (
            label_font.get("family") or label_font
        )
    if label_font_size is not None:
        out["label_font_size"] = label_font_size
    if label_font_color is not None:
        out["label_font_color"] = label_font_color
    if value_font is not None:
        out["value_font"] = value_font if not isinstance(value_font, dict) else (
            value_font.get("family") or value_font
        )
    if value_font_size is not None:
        out["value_font_size"] = value_font_size
    if value_font_color is not None:
        out["value_font_color"] = value_font_color
    if (
        label_font == value_font
        and label_font_size == value_font_size
        and label_font_color == value_font_color
    ):
        if label_font is not None:
            out["font"] = out.get("label_font", label_font)
        if label_font_size is not None:
            out["font_size"] = label_font_size
        if label_font_color is not None:
            out["font_color"] = label_font_color
    return out


def extract_tabular_rows(
    cells: list[dict],
    *,
    header_row: int | None = None,
    table_index: int,
) -> list[dict]:
    """按表头行 + 数据行聚合为 merged.json 的 bom/revisions 行。"""
    by_row: dict[int, dict[int, dict]] = {}
    for c in cells:
        by_row.setdefault(c["row"], {})[c["col"]] = c

    if not by_row:
        return []

    if header_row is None:
        header_row = detect_bom_header_row(cells)

    header_cells = by_row.get(header_row, {})
    if not header_cells:
        header_row = min(by_row)
        header_cells = by_row[header_row]

    col_keys: dict[int, str] = {}
    for col in sorted(header_cells):
        col_keys[col] = _header_key(header_cells[col]["text"]) or f"col_{col}"

    rows_out: list[dict] = []
    for row in sorted(by_row):
        if row == header_row:
            continue
        row_cells = by_row[row]
        if not row_cells:
            continue

        record: dict[str, Any] = {}
        cell_ids: list[str] = []
        row_cell_map: dict[str, dict] = {}
        has_value = False

        for col in sorted(row_cells):
            cell = row_cells[col]
            key = col_keys.get(col, f"col_{col}")
            val = cell["text"].replace("\n", " ").strip()
            record[key] = val
            cell_ids.append(cell["id"])
            row_cell_map[key] = cell
            if val:
                has_value = True

        if not has_value:
            continue

        record["cell_ids"] = cell_ids
        record["_fonts"] = fonts_for_row(row_cell_map)
        record["_source_table_index"] = table_index
        rows_out.append(record)

    return rows_out


def enrich_tabular_rows(
    rows: list[dict],
    cells_by_id: dict[str, dict],
    page_w: float,
    page_h: float,
) -> None:
    for row in rows:
        bb = box_from_cell_ids(row.get("cell_ids") or [], cells_by_id, page_w, page_h)
        if bb is not None:
            row["box_page_norm"] = bb


def cell_style_snapshot(cell: dict | None, *, cell_id: str | None = None) -> dict[str, Any]:
    """从单个 cell 抽出字体/字号/颜色（一条证据样式）。

    若 cell 带非空 ``text_runs``，样式以 runs 为准，并附带 ``text_runs`` / ``text_runs_mixed``。
    """
    from text_extract_service.dwg_text.table_io import (
        normalize_text_runs,
        primary_font_from_text_runs,
        text_runs_are_mixed,
    )

    cell = cell or {}
    cid = cell_id or str(cell.get("id") or "")
    runs = cell.get("text_runs")
    if not isinstance(runs, list) or not runs:
        runs = normalize_text_runs(cell.get("text_runs"))
    else:
        # 已归一化的 runs（含 float font_size）直接用；若仍是上游原始结构再归一一次
        if runs and isinstance(runs[0], dict) and "font_size" in runs[0] and isinstance(runs[0].get("font_size"), str):
            runs = normalize_text_runs(runs)

    font = cell.get("font")
    if isinstance(font, dict):
        family = font.get("family") or font.get("name") or font
        color = cell.get("font_color")
        if color is None:
            color = font.get("color")
        size = cell.get("font_size")
    else:
        family = font
        color = cell.get("font_color")
        size = cell.get("font_size")

    if runs:
        pf, ps, pc = primary_font_from_text_runs(runs)
        if pf is not None:
            family = pf
        if ps is not None:
            size = ps
        if pc is not None:
            color = pc

    snap: dict[str, Any] = {"cell_id": cid, "text": str(cell.get("text") or "")}
    if family is not None:
        snap["font"] = family
    if size is not None:
        snap["font_size"] = size
    if color is not None:
        snap["font_color"] = color
    if runs:
        snap["text_runs"] = list(runs)
        snap["text_runs_mixed"] = bool(cell.get("text_runs_mixed")) if cell.get("text_runs_mixed") is not None else text_runs_are_mixed(runs)
    return snap


def styles_are_uniform(styles: list[dict[str, Any]]) -> bool:
    if len(styles) <= 1:
        # 单 cell 但内部混排 → 仍视为不统一
        if len(styles) == 1 and styles[0].get("text_runs_mixed"):
            return False
        return True
    keys = ("font", "font_size", "font_color")
    first = styles[0]
    if first.get("text_runs_mixed"):
        return False
    for s in styles[1:]:
        if s.get("text_runs_mixed"):
            return False
        for k in keys:
            if s.get(k) != first.get(k):
                return False
    return True


def styles_for_cell_ids(
    cell_ids: list[str],
    cells_by_id: dict[str, dict],
) -> list[dict[str, Any]]:
    """按 id 顺序列出每个 cell 的样式；供多 cell 合并条目展示。"""
    out: list[dict[str, Any]] = []
    for cid in cell_ids or []:
        cell = cells_by_id.get(cid)
        if not cell:
            out.append({"cell_id": cid, "text": "", "missing": True})
            continue
        out.append(cell_style_snapshot(cell, cell_id=cid))
    return out


def enrich_title_block(
    rows: list[dict],
    cells_by_id: dict[str, dict],
    page_w: float,
    page_h: float,
    *,
    table_index: int = 0,
) -> list[dict]:
    cleaned: list[dict] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        cell_ids = row.get("cell_ids") or []
        label_ids = row.get("label_ids") or []
        value_ids = row.get("value_ids") or []
        if isinstance(cell_ids, str):
            cell_ids = [cell_ids]
        if isinstance(label_ids, str):
            label_ids = [label_ids]
        if isinstance(value_ids, str):
            value_ids = [value_ids]
        label_ids = normalize_cell_ids([str(x) for x in label_ids if x is not None], table_index)
        value_ids = normalize_cell_ids([str(x) for x in value_ids if x is not None], table_index)
        cell_ids = normalize_cell_ids([str(x) for x in cell_ids if x is not None], table_index)
        if not cell_ids:
            seen: set[str] = set()
            merged_ids: list[str] = []
            for cid in label_ids + value_ids:
                if cid not in seen:
                    seen.add(cid)
                    merged_ids.append(cid)
            cell_ids = merged_ids

        out: dict[str, Any] = {
            "label": row.get("label"),
            "value": row.get("value"),
            "cell_ids": cell_ids,
        }
        if label_ids:
            out["label_ids"] = label_ids
        if value_ids:
            out["value_ids"] = value_ids
        bb = box_from_cell_ids(cell_ids, cells_by_id, page_w, page_h)
        if bb is not None:
            out["box_page_norm"] = bb

        # 逐 cell 样式（多 cell 合并时可能不一致）；标量字段仍取侧内首格作「代表值」
        label_styles = styles_for_cell_ids(label_ids, cells_by_id) if label_ids else []
        value_styles = styles_for_cell_ids(value_ids, cells_by_id) if value_ids else []
        if not label_styles and not value_styles and cell_ids:
            # 无 label/value 拆分时，整组挂到 cell_styles
            all_styles = styles_for_cell_ids(cell_ids, cells_by_id)
            out["cell_styles"] = all_styles
            out["cell_styles_uniform"] = styles_are_uniform(all_styles)
        if label_styles:
            out["label_cell_styles"] = label_styles
            out["label_styles_uniform"] = styles_are_uniform(label_styles)
        if value_styles:
            out["value_cell_styles"] = value_styles
            out["value_styles_uniform"] = styles_are_uniform(value_styles)

        if label_ids or value_ids:
            def _pick_first(ids: list[str]) -> dict[str, Any]:
                if not ids:
                    return {}
                return cell_style_snapshot(cells_by_id.get(ids[0]), cell_id=ids[0])

            lf = _pick_first(label_ids)
            vf = _pick_first(value_ids)
            if lf.get("font") is not None:
                out["label_font"] = lf["font"]
            if lf.get("font_size") is not None:
                out["label_font_size"] = lf["font_size"]
            if lf.get("font_color") is not None:
                out["label_font_color"] = lf["font_color"]
            if vf.get("font") is not None:
                out["value_font"] = vf["font"]
            if vf.get("font_size") is not None:
                out["value_font_size"] = vf["font_size"]
            if vf.get("font_color") is not None:
                out["value_font_color"] = vf["font_color"]
            if (
                lf.get("font") == vf.get("font")
                and lf.get("font_size") == vf.get("font_size")
                and lf.get("font_color") == vf.get("font_color")
            ):
                if lf.get("font") is not None:
                    out["font"] = lf["font"]
                if lf.get("font_size") is not None:
                    out["font_size"] = lf["font_size"]
                if lf.get("font_color") is not None:
                    out["font_color"] = lf["font_color"]
        else:
            out.update(_title_row_fonts(
                cell_ids,
                cells_by_id,
                row.get("label"),
                row.get("value"),
            ))

        audit_style: dict[str, Any] = {}
        for src_f, src_s, src_c, dst_f, dst_s, dst_c in (
            ("value_font", "value_font_size", "value_font_color", "font", "font_size", "color"),
            ("font", "font_size", "font_color", "font", "font_size", "color"),
            ("label_font", "label_font_size", "label_font_color", "font", "font_size", "color"),
        ):
            if audit_style:
                break
            if out.get(src_f) is not None:
                audit_style[dst_f] = out[src_f]
            if out.get(src_s) is not None:
                audit_style[dst_s] = out[src_s]
            if out.get(src_c) is not None:
                audit_style[dst_c] = out[src_c]
        if audit_style:
            out["style"] = audit_style

        cleaned.append(out)
    return cleaned


def build_cells_by_id_from_json(json_path: Path) -> dict[str, dict]:
    data = load_table_json(json_path)
    cells_by_id: dict[str, dict] = {}
    for ti, block in enumerate(table_blocks(data)):
        for cell in collect_table_cells(block, ti):
            cells_by_id[cell["id"]] = cell
    return cells_by_id


def refresh_merged_title_fonts(merged: dict[str, Any], json_path: Path) -> None:
    rows = merged.get("title_block") or []
    if not rows or not json_path.is_file():
        return
    cells_by_id = build_cells_by_id_from_json(json_path)
    page = merged.get("page_size") or {}
    page_w = float(page.get("width") or 1)
    page_h = float(page.get("height") or 1)
    table_index = 0
    for row in rows:
        for cid in row.get("cell_ids") or []:
            parsed = _parse_id(str(cid))
            if parsed:
                table_index = parsed[0]
                break
        if table_index:
            break
    merged["title_block"] = enrich_title_block(
        rows,
        cells_by_id,
        page_w,
        page_h,
        table_index=table_index,
    )


def build_cells_prompt(cells: list[dict], *, short_id: bool = MASK_LABEL_SHORT_ID) -> str:
    payload = [
        {"id": cell_label_id(c, short_id=short_id), "text": c["text"]}
        for c in cells
        if c["text"].strip()
    ][:MAX_CELLS_IN_PROMPT]
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _vlm_http_headers(token: str) -> dict:
    from text_extract_service.pipeline.vlm_runtime import vlm_http_headers

    return vlm_http_headers(token)


def call_vlm_title(masked_path: Path, cells: list[dict]) -> dict:
    api_base, model_name, token = _vlm_config()
    cells_json = build_cells_prompt(cells)
    prompt = TITLE_VLM_PROMPT.format(cells_json=cells_json)
    data_uri = _image_to_data_uri(Image.open(masked_path).convert("RGB"))
    resp = requests.post(
        f"{api_base}/chat/completions",
        headers=_vlm_http_headers(token),
        json={
            "model": model_name,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": data_uri}},
                ],
            }],
            "temperature": 0,
            "chat_template_kwargs": {"enable_thinking": False},
        },
        timeout=VLM_TIMEOUT,
    )
    if resp.status_code >= 400:
        import logging

        from pipeline_shared.model_log import log_model_http_error

        log_model_http_error(logging.getLogger(__name__), resp, kind="text_vlm", model=model_name)
    resp.raise_for_status()
    content = resp.json()["choices"][0]["message"]["content"]
    return parse_json_from_vlm(content)


def load_classify_index(path: Path) -> dict[str, dict]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    index: dict[str, dict] = {}
    for entry in raw:
        json_path = Path(entry["json"])
        index[json_path.stem.replace("_Table", "") if json_path.name.endswith("_Table.json") else json_path.stem] = entry
        index[json_path.stem] = entry
        index[json_path.name] = entry
    return index


def lookup_classify(classify_index: dict[str, dict], json_path: Path) -> dict | None:
    for key in (json_path.name, json_path.stem, json_path.stem.replace("_Table", "")):
        if key in classify_index:
            return classify_index[key]
    return None


def process_drawing(
    json_path: Path,
    classify_entry: dict,
    *,
    output_dir: Path | None = None,
) -> dict:
    data = load_table_json(json_path)
    pdf_path = Path(classify_entry.get("pdf") or find_pdf_for_json(json_path))
    if not pdf_path.is_file():
        raise FileNotFoundError(f"找不到 PDF: {pdf_path}")

    page_w = float(classify_entry.get("page_w") or 0)
    page_h = float(classify_entry.get("page_h") or 0)
    if page_w <= 0 or page_h <= 0:
        import fitz as _fitz
        with _fitz.open(pdf_path) as doc:
            rect = doc[0].rect
            page_w, page_h = float(rect.width), float(rect.height)

    scale = render_scale_for_page(page_w, page_h)
    page_img, page_w, page_h, scale = render_page_image(pdf_path, scale)

    stem = json_path.name[:-len("_Table.json")] if json_path.name.endswith("_Table.json") else json_path.stem
    out_root = (output_dir or OUTPUT_DIR) / stem
    tables_root = out_root / "tables"

    type_by_index = {
        int(t["table_index"]): t.get("table_type", "other")
        for t in (classify_entry.get("tables") or [])
    }

    merged: dict[str, Any] = {
        "source_json": str(json_path.resolve()),
        "source_pdf": str(pdf_path.resolve()),
        "page_size": {"width": page_w, "height": page_h},
        "title_block": [],
        "bom": [],
        "revisions": [],
        "tables_meta": [],
    }

    blocks = table_blocks(data)
    all_cells_by_id: dict[str, dict] = {}

    for ti, block in enumerate(blocks):
        bounds = table_corner_bounds_pdf_pt(block)
        if bounds is None:
            continue

        table_type = type_by_index.get(ti, "other")
        if table_type == "other":
            cls_tables = classify_entry.get("tables") or []
            cls_method = next(
                (t.get("method", "vlm") for t in cls_tables if int(t.get("table_index", -1)) == ti),
                "vlm",
            )
            merged["tables_meta"].append({
                "table_index": ti,
                "table_type": "other",
                "cell_count": 0,
                "classify_method": cls_method,
                "skipped": True,
            })
            continue

        cells = collect_table_cells(block, ti)
        for c in cells:
            all_cells_by_id[c["id"]] = c

        crop_bounds = crop_bounds_with_padding(bounds)
        crop_img = crop_table_from_page(
            page_img, bounds, page_h=page_h, scale=scale, padding_pt=CROP_PADDING_PT,
        )

        table_dir = tables_root / f"table{ti}"
        table_dir.mkdir(parents=True, exist_ok=True)

        if SAVE_CROP:
            crop_img.save(table_dir / "crop.png")

        whiten = build_whiten_image(crop_img, cells, crop_bounds, page_h=page_h, scale=scale)
        if SAVE_WHITEN:
            whiten.save(table_dir / "whiten.png")

        label_lp = {
            "short_id": MASK_LABEL_SHORT_ID,
            "max_font_size": MASK_LABEL_MAX_FONT,
            "padding_px": MASK_LABEL_PADDING_PX,
        }
        masked = build_masked_image(whiten, cells, **label_lp)
        if SAVE_MASKED:
            masked.save(table_dir / "masked.png")

        if SAVE_CELLS_JSON:
            _write_json(table_dir / "cells.json", {
                "table_index": ti,
                "table_type": table_type,
                "crop_bounds_pdf": list(crop_bounds),
                "scale": scale,
                "cells": cells,
                "mask_params": {
                    "shrink_pt": MASK_SHRINK_PT,
                    "shrink_ratio": MASK_SHRINK_RATIO,
                },
                "mask_label_params": label_lp,
            })

        cls_tables = classify_entry.get("tables") or []
        cls_method = next(
            (t.get("method", "vlm") for t in cls_tables if int(t.get("table_index", -1)) == ti),
            "vlm",
        )
        merged["tables_meta"].append({
            "table_index": ti,
            "table_type": table_type,
            "cell_count": len(cells),
            "classify_method": cls_method,
            "artifacts_dir": str(table_dir.resolve()),
        })

        table_result: dict[str, Any] = {"table_index": ti, "table_type": table_type}

        if table_type == "标题栏" and cells:
            if RUN_VLM_TITLE:
                try:
                    vlm_raw = call_vlm_title(table_dir / "masked.png", cells)
                    if SAVE_VLM_RAW:
                        _write_json(table_dir / "vlm_title_raw.json", vlm_raw)
                    tb = enrich_title_block(
                        vlm_raw.get("title_block") or [],
                        all_cells_by_id,
                        page_w,
                        page_h,
                        table_index=ti,
                    )
                    merged["title_block"].extend(tb)
                    table_result["title_block"] = tb
                except Exception as exc:
                    table_result["error"] = str(exc)
                    _log(f"  [WARN] table{ti} VLM 标题栏失败: {exc}")
            else:
                table_result["skipped"] = "RUN_VLM_TITLE=False"

        elif table_type == "明细表" and cells:
            rows = extract_tabular_rows(cells, table_index=ti)
            enrich_tabular_rows(rows, all_cells_by_id, page_w, page_h)
            merged["bom"].extend(rows)
            table_result["bom"] = rows

        elif table_type == "变更栏" and cells:
            rows = extract_tabular_rows(cells, header_row=CHANGE_HEADER_ROW, table_index=ti)
            enrich_tabular_rows(rows, all_cells_by_id, page_w, page_h)
            merged["revisions"].extend(rows)
            table_result["revisions"] = rows

        else:
            table_result["skipped"] = table_type

        if SAVE_TABLE_RESULT:
            _write_json(table_dir / "extract.json", table_result)

    final_dir = out_root / "final"
    final_dir.mkdir(parents=True, exist_ok=True)
    _write_json(final_dir / "merged.json", merged)
    return merged


def main() -> int:
    if not CLASSIFY_PATH.is_file():
        _log(f"缺少分类结果: {CLASSIFY_PATH}\n请先运行 classify_prt_table_by_vlm.py")
        return 1

    classify_index = load_classify_index(CLASSIFY_PATH)
    entries = list(classify_index.values())
    seen_json: set[str] = set()
    unique_entries: list[dict] = []
    for e in entries:
        jp = str(e.get("json"))
        if jp in seen_json:
            continue
        seen_json.add(jp)
        unique_entries.append(e)

    if ONLY_JSON_STEM:
        unique_entries = [
            e for e in unique_entries
            if ONLY_JSON_STEM in Path(e["json"]).stem
        ]

    _log(f"结构化 {len(unique_entries)} 个图纸 → {OUTPUT_DIR}")
    ok, fail = 0, 0
    for entry in unique_entries:
        json_path = Path(entry["json"])
        _log(f"\n▶ {json_path.name}")
        try:
            merged = process_drawing(json_path, entry)
            _log(
                f"  title={len(merged['title_block'])} "
                f"bom={len(merged['bom'])} "
                f"rev={len(merged['revisions'])}"
            )
            ok += 1
        except Exception as exc:
            fail += 1
            _log(f"  [FAIL] {exc}")

    _log(f"\n完成: 成功 {ok}, 失败 {fail}")
    return 0 if fail == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
