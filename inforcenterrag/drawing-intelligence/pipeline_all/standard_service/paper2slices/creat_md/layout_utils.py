from __future__ import annotations

from typing import Any


def box_area(box: list[float]) -> float:
    if not box or len(box) < 4:
        return 0.0
    return float(max(box[2] - box[0], 0)) * float(max(box[3] - box[1], 0))


def overlap_ratio(inner_box: list[float], outer_box: list[float]) -> float:
    x1 = max(inner_box[0], outer_box[0])
    y1 = max(inner_box[1], outer_box[1])
    x2 = min(inner_box[2], outer_box[2])
    y2 = min(inner_box[3], outer_box[3])
    if x2 <= x1 or y2 <= y1:
        return 0.0
    inter = (x2 - x1) * (y2 - y1)
    area = max((inner_box[2] - inner_box[0]) * (inner_box[3] - inner_box[1]), 1.0)
    return inter / area


def merge_boxes(boxes: list[list[float]]) -> list[int]:
    xs1 = [b[0] for b in boxes]
    ys1 = [b[1] for b in boxes]
    xs2 = [b[2] for b in boxes]
    ys2 = [b[3] for b in boxes]
    return [int(min(xs1)), int(min(ys1)), int(max(xs2)), int(max(ys2))]


def clamp_box(box: list[float], w: int, h: int) -> list[int] | None:
    x1 = int(max(0, min(box[0], box[2])))
    y1 = int(max(0, min(box[1], box[3])))
    x2 = int(min(w, max(box[0], box[2])))
    y2 = int(min(h, max(box[1], box[3])))
    if x2 <= x1 or y2 <= y1:
        return None
    return [x1, y1, x2, y2]


def suppress_nested_boxes(
    items: list[tuple[str, list[float]]],
    containment_min: float = 0.88,
) -> list[tuple[str, list[float]]]:
    if len(items) <= 1:
        return items
    n = len(items)
    areas = [box_area(b) for _, b in items]
    order = sorted(range(n), key=lambda i: areas[i], reverse=True)
    kept: list[tuple[str, list[float]]] = []
    kept_boxes: list[list[float]] = []
    eps = 1e-3
    for i in order:
        label, box = items[i]
        a_in = areas[i]
        nested = False
        for outer in kept_boxes:
            if box_area(outer) <= a_in + eps:
                continue
            if overlap_ratio(box, outer) >= containment_min:
                nested = True
                break
        if not nested:
            kept.append((label, box))
            kept_boxes.append(box)
    kept.sort(key=lambda it: (it[1][1], it[1][0]))
    return kept


def h_overlap_ratio(a: list[float], b: list[float]) -> float:
    inter = min(a[2], b[2]) - max(a[0], b[0])
    if inter <= 0:
        return 0.0
    a_w = max(a[2] - a[0], 1)
    b_w = max(b[2] - b[0], 1)
    return inter / float(min(a_w, b_w))


def vertical_distance_upper_lower(upper: list[float], lower: list[float]) -> float:
    return lower[1] - upper[3]


def caption_position_ok(
    caption_label: str,
    caption_box: list[float],
    figures: list[tuple[str, list[float]]],
) -> bool:
    if caption_label == "figure_title":
        targets = {"image", "chart"}
    elif caption_label == "table_title":
        targets = {"table"}
    else:
        return True

    candidates = [
        (t, b) for t, b in figures if t in targets and h_overlap_ratio(caption_box, b) >= 0.2
    ]
    if not candidates:
        return True

    def dist(_t: str, box: list[float]) -> float:
        return abs(vertical_distance_upper_lower(box, caption_box))

    _, nearest = min(candidates, key=lambda it: dist(it[0], it[1]))
    if caption_label == "figure_title":
        return caption_box[1] >= nearest[3] - 10
    return caption_box[3] <= nearest[1] + 10


def parse_layout_boxes(
    layout_data: dict[str, Any],
    img_w: int,
    img_h: int,
    layout_w: int | None = None,
    layout_h: int | None = None,
) -> list[dict[str, Any]]:
    """将 res_page_*.json 或 predict 结果转为统一 box 列表。"""
    boxes_raw = layout_data.get("boxes") or []
    if layout_w and layout_h and layout_w > 0 and layout_h > 0:
        sx = img_w / layout_w
        sy = img_h / layout_h
        if abs(sx - 1.0) < 0.01:
            sx = 1.0
        if abs(sy - 1.0) < 0.01:
            sy = 1.0
    else:
        sx = sy = 1.0

    out: list[dict[str, Any]] = []
    for b in boxes_raw:
        coord = b.get("coordinate") or b.get("coord") or []
        if len(coord) < 4:
            continue
        x1, y1, x2, y2 = coord[0] * sx, coord[1] * sy, coord[2] * sx, coord[3] * sy
        cb = clamp_box([x1, y1, x2, y2], img_w, img_h)
        if not cb:
            continue
        out.append({
            "label": b.get("label", "text"),
            "score": float(b.get("score", 0)),
            "box": cb,
        })
    out.sort(key=lambda x: (x["box"][1], x["box"][0]))
    return out


def box_vertical_overlap_ratio(box: list[int], y1: float, y2: float) -> float:
    by1, by2 = box[1], box[3]
    inter = min(by2, y2) - max(by1, y1)
    if inter <= 0:
        return 0.0
    h = max(by2 - by1, 1)
    return inter / h
