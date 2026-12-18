"""文本区域版面级坐标（按解析条目 / 裁片聚类）。"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Union

RegionValue = Union[List[float], List[List[float]]]


def _merge_boxes(boxes: List[List[float]]) -> Optional[List[float]]:
    if not boxes:
        return None
    xs1 = [b[0] for b in boxes]
    ys1 = [b[1] for b in boxes]
    xs2 = [b[2] for b in boxes]
    ys2 = [b[3] for b in boxes]
    return [min(xs1), min(ys1), max(xs2), max(ys2)]


def _crop_to_norm(crop: Dict[str, Any], page_w: int, page_h: int) -> Optional[List[float]]:
    xy = crop.get("page_xyxy")
    if not isinstance(xy, list) or len(xy) != 4 or page_w <= 0 or page_h <= 0:
        return None
    x1, y1, x2, y2 = (float(v) for v in xy)
    return [
        round(x1 / page_w * 1000.0, 2),
        round(y1 / page_h * 1000.0, 2),
        round(x2 / page_w * 1000.0, 2),
        round(y2 / page_h * 1000.0, 2),
    ]


def _item_boxes(items: Any) -> List[List[float]]:
    boxes: List[List[float]] = []
    if not isinstance(items, list):
        return boxes
    for row in items:
        if isinstance(row, dict):
            bb = row.get("box_page_norm")
            if isinstance(bb, list) and len(bb) == 4:
                boxes.append([float(v) for v in bb])
    return boxes


def _box_gap(a: List[float], b: List[float]) -> float:
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    dx = max(0.0, max(bx1 - ax2, ax1 - bx2))
    dy = max(0.0, max(by1 - ay2, ay1 - by2))
    return math.hypot(dx, dy)


def cluster_and_merge_boxes(
    boxes: List[List[float]],
    *,
    gap_threshold: float = 100.0,
) -> List[List[float]]:
    """将相距较远的框分成多簇，每簇再合并为一个外接矩形。"""
    if not boxes:
        return []
    clusters: List[List[List[float]]] = []
    for box in boxes:
        placed = False
        for cluster in clusters:
            merged = _merge_boxes(cluster)
            if merged is not None and _box_gap(merged, box) <= gap_threshold:
                cluster.append(box)
                placed = True
                break
        if not placed:
            clusters.append([box])
    out: List[List[float]] = []
    for cluster in clusters:
        merged = _merge_boxes(cluster)
        if merged is not None:
            out.append([round(v, 2) for v in merged])
    return out


def _source_crop_ids(items: Any) -> List[str]:
    if not isinstance(items, list):
        return []
    ids: List[str] = []
    seen = set()
    for row in items:
        if not isinstance(row, dict):
            continue
        cid = str(row.get("_source_crop") or "").strip()
        if cid and cid not in seen:
            seen.add(cid)
            ids.append(cid)
    return ids


def _region_from_items(items: Any) -> Optional[List[float]]:
    merged = _merge_boxes(_item_boxes(items))
    if merged is None:
        return None
    return [round(v, 2) for v in merged]


def _region_from_source_crops(
    items: Any,
    crops: List[Dict[str, Any]],
    page_w: int,
    page_h: int,
) -> Optional[List[float]]:
    crop_map = {
        str(c.get("crop_id")): c
        for c in (crops or [])
        if isinstance(c, dict) and c.get("crop_id")
    }
    boxes: List[List[float]] = []
    for cid in _source_crop_ids(items):
        crop = crop_map.get(cid)
        if not crop:
            continue
        box = _crop_to_norm(crop, page_w, page_h)
        if box is not None:
            boxes.append(box)
    merged = _merge_boxes(boxes)
    if merged is None:
        return None
    return [round(v, 2) for v in merged]


def _resolve_single_region(
    items: Any,
    crops: List[Dict[str, Any]],
    page_w: int,
    page_h: int,
) -> Optional[List[float]]:
    return _region_from_items(items) or _region_from_source_crops(items, crops, page_w, page_h)


def _resolve_tech_regions(
    items: Any,
    crops: List[Dict[str, Any]],
    page_w: int,
    page_h: int,
    *,
    gap_threshold: float = 100.0,
) -> List[List[float]]:
    item_boxes = _item_boxes(items)
    if item_boxes:
        return cluster_and_merge_boxes(item_boxes, gap_threshold=gap_threshold)

    note_boxes: List[List[float]] = []
    crop_ids = _source_crop_ids(items)
    crop_map = {
        str(c.get("crop_id")): c
        for c in (crops or [])
        if isinstance(c, dict) and c.get("crop_id")
    }
    if crop_ids:
        for cid in crop_ids:
            crop = crop_map.get(cid)
            if not crop:
                continue
            box = _crop_to_norm(crop, page_w, page_h)
            if box is not None:
                note_boxes.append(box)
    else:
        for crop in crops or []:
            if not isinstance(crop, dict):
                continue
            if str(crop.get("region_type") or "").lower() != "note":
                continue
            box = _crop_to_norm(crop, page_w, page_h)
            if box is not None:
                note_boxes.append(box)

    if not note_boxes:
        return []
    if len(note_boxes) == 1:
        return [note_boxes[0]]
    return cluster_and_merge_boxes(note_boxes, gap_threshold=gap_threshold)


def compute_text_area_regions(
    crops: List[Dict[str, Any]],
    page_size: Dict[str, Any],
    *,
    title_block: Any = None,
    bom: Any = None,
    revisions: Any = None,
    technical_requirements: Any = None,
    additional_block: Any = None,
    tech_gap_threshold: float = 100.0,
) -> Dict[str, RegionValue]:
    """计算各文本区域高亮框。

    - 标题栏 / 明细栏 / 变更栏 / 附加栏：优先按解析条目 box 合并；否则按条目来源裁片合并。
    - 技术要求：支持多处分散区域，相距超过阈值时分框展示。
    """
    page_w = int(page_size.get("width") or 0)
    page_h = int(page_size.get("height") or 0)
    regions: Dict[str, RegionValue] = {}

    for key, items in (
        ("title_block", title_block),
        ("bom", bom),
        ("revisions", revisions),
        ("additional_block", additional_block),
    ):
        box = _resolve_single_region(items, crops, page_w, page_h)
        if box is not None:
            regions[key] = box

    tech_boxes = _resolve_tech_regions(
        technical_requirements,
        crops,
        page_w,
        page_h,
        gap_threshold=tech_gap_threshold,
    )
    if len(tech_boxes) == 1:
        regions["technical_requirements"] = tech_boxes[0]
    elif len(tech_boxes) > 1:
        regions["technical_requirements"] = tech_boxes

    return regions


def region_boxes_for_area(regions: Dict[str, Any], area: str) -> List[List[float]]:
    """将 regions[area] 规范化为 box 列表。"""
    val = (regions or {}).get(area)
    if val is None:
        return []
    if isinstance(val, list) and len(val) == 4 and all(isinstance(x, (int, float)) for x in val):
        return [[float(v) for v in val]]
    if isinstance(val, list) and val and isinstance(val[0], list):
        out: List[List[float]] = []
        for item in val:
            if isinstance(item, list) and len(item) == 4:
                out.append([float(v) for v in item])
        return out
    return []
