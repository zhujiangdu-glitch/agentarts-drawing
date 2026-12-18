"""几何与坐标工具（像素坐标，原点左上）。"""

from __future__ import annotations

from typing import Iterable, List, Sequence


def normalize_xyxy(bbox: Sequence[float]) -> List[float]:
    x1, y1, x2, y2 = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
    return [min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)]


def bbox_area(bbox: Sequence[float]) -> float:
    x1, y1, x2, y2 = normalize_xyxy(bbox)
    return max(0.0, x2 - x1) * max(0.0, y2 - y1)


def intersection_area(a: Sequence[float], b: Sequence[float]) -> float:
    ax1, ay1, ax2, ay2 = normalize_xyxy(a)
    bx1, by1, bx2, by2 = normalize_xyxy(b)
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    return float((ix2 - ix1) * (iy2 - iy1))


def cover_ratio(inner: Sequence[float], outer: Sequence[float]) -> float:
    """inner 有多少面积落在 outer 内（inner 面积 / 交集）。"""
    ia = bbox_area(inner)
    if ia <= 0:
        return 0.0
    return intersection_area(inner, outer) / ia


def iou(a: Sequence[float], b: Sequence[float]) -> float:
    """两框 IoU = 交集面积 / 并集面积。"""
    inter = intersection_area(a, b)
    if inter <= 0:
        return 0.0
    union = bbox_area(a) + bbox_area(b) - inter
    if union <= 0:
        return 0.0
    return inter / union


def pdf_bbox_to_pixel(
    bbox: Sequence[float],
    *,
    pdf_width_pt: float,
    pdf_height_pt: float,
    image_width: int,
    image_height: int,
) -> List[float]:
    """PDF pt（左下原点 [left,bottom,right,top]）→ 像素 xyxy（左上原点）。"""
    if pdf_width_pt <= 0 or pdf_height_pt <= 0:
        return normalize_xyxy(bbox)
    left, bottom, right, top = (
        float(bbox[0]),
        float(bbox[1]),
        float(bbox[2]),
        float(bbox[3]),
    )
    sx = image_width / pdf_width_pt
    sy = image_height / pdf_height_pt
    x1 = left * sx
    x2 = right * sx
    y1 = image_height - top * sy
    y2 = image_height - bottom * sy
    return normalize_xyxy([x1, y1, x2, y2])


def bbox_key(bbox: Sequence[float], *, precision: int = 2) -> tuple[float, float, float, float]:
    x1, y1, x2, y2 = normalize_xyxy(bbox)
    p = precision
    return (round(x1, p), round(y1, p), round(x2, p), round(y2, p))


def max_drawing_cover(item_bbox: Sequence[float], drawing_boxes: Iterable[Sequence[float]]) -> float:
    best = 0.0
    for db in drawing_boxes:
        best = max(best, cover_ratio(item_bbox, db))
    return best
