"""解析 CAD 标注 JSON 并做前置过滤、同坐标合并。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List

from dimension_service.dwg_drawing.geometry import bbox_area, bbox_key, pdf_bbox_to_pixel


@dataclass
class CadAnnotation:
    """合并前的逻辑标注（同坐标仅一条，可含多类别）。"""

    bbox_px: List[float]
    page_index: int
    categories: List[str] = field(default_factory=list)
    cad_type: str = ""
    raw_text: str = ""
    sourcetype: str = ""
    extras: Dict[str, Any] = field(default_factory=dict)

    @property
    def is_unknown_type(self) -> bool:
        t = (self.cad_type or "").strip().lower()
        return not t or t in {"unknown", "unk", "none"}


def _read_json(path: Path) -> object:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            return json.loads(raw.decode(enc))
        except UnicodeDecodeError:
            continue
        except json.JSONDecodeError:
            if enc.startswith("utf-8"):
                raise
    raise ValueError(f"无法解码 JSON: {path}")


def _items_from_page(page: dict, page_index: int) -> List[dict]:
    out: List[dict] = []
    cat_map = page.get("dimensions")
    if not isinstance(cat_map, dict):
        return out
    for cat_name, rows in cat_map.items():
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            bbox = row.get("bbox") or []
            if len(bbox) < 4:
                continue
            item = dict(row)
            item["category"] = cat_name
            item["page_index"] = page_index
            out.append(item)
    return out


def extract_pages(data: object) -> List[tuple[int, List[dict]]]:
    if isinstance(data, dict) and isinstance(data.get("pages"), list):
        pages: List[tuple[int, List[dict]]] = []
        for i, page in enumerate(data["pages"]):
            if not isinstance(page, dict):
                continue
            idx = page.get("page_index", i)
            try:
                page_index = int(idx)
            except (TypeError, ValueError):
                page_index = i
            pages.append((page_index, _items_from_page(page, page_index)))
        return pages
    return [(0, [])]


def ingest_json_page(
    json_path: Path,
    page_index_0: int,
    *,
    pdf_width_pt: float,
    pdf_height_pt: float,
    image_width: int,
    image_height: int,
    max_bbox_area_ratio: float,
) -> tuple[List[CadAnnotation], dict]:
    """解析单页 CAD 标注，返回合并后的列表与统计。"""
    data = _read_json(json_path)
    page_area = float(image_width * image_height)
    stats = {
        "raw_count": 0,
        "after_large_filter": 0,
        "after_dedupe": 0,
    }
    raw_rows: List[dict] = []
    for pidx, rows in extract_pages(data):
        if pidx != page_index_0:
            continue
        raw_rows.extend(rows)

    stats["raw_count"] = len(raw_rows)
    grouped: Dict[tuple, CadAnnotation] = {}

    for row in raw_rows:
        bbox_pt = row.get("bbox") or []
        if len(bbox_pt) < 4:
            continue
        x1, y1, x2, y2 = (float(bbox_pt[0]), float(bbox_pt[1]), float(bbox_pt[2]), float(bbox_pt[3]))
        bbox_pt_norm = [min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)]
        bbox_px = pdf_bbox_to_pixel(
            bbox_pt_norm,
            pdf_width_pt=pdf_width_pt,
            pdf_height_pt=pdf_height_pt,
            image_width=image_width,
            image_height=image_height,
        )
        if page_area > 0 and bbox_area(bbox_px) / page_area > max_bbox_area_ratio:
            continue

        key = bbox_key(bbox_px)
        cat = str(row.get("category") or "").strip()
        cad_type = str(row.get("type") or "").strip()
        ann = grouped.get(key)
        if ann is None:
            ann = CadAnnotation(
                bbox_px=bbox_px,
                page_index=page_index_0,
                cad_type=cad_type,
                raw_text=str(row.get("raw_text") or "").strip(),
                sourcetype=str(row.get("sourcetype") or "").strip(),
                extras={k: v for k, v in row.items() if k not in {"bbox", "category", "type", "raw_text", "sourcetype", "page_index"}},
            )
            grouped[key] = ann
        if cat and cat not in ann.categories:
            ann.categories.append(cat)
        if ann.is_unknown_type and cad_type and not ann.is_unknown_type:
            ann.cad_type = cad_type
        if not ann.raw_text:
            ann.raw_text = str(row.get("raw_text") or "").strip()

    stats["after_large_filter"] = len(grouped)
    stats["after_dedupe"] = len(grouped)
    return list(grouped.values()), stats
