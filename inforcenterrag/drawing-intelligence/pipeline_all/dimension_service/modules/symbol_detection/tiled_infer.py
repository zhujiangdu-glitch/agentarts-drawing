"""整图滑窗 YOLO 推理 + 全局 NMS 合并（含 tile 裁切边降权）。"""

from __future__ import annotations

import cv2
import numpy as np

from .tiling import build_tile_specs


def build_infer_tile_specs(
    w: int,
    h: int,
    tile_size: int,
    overlap: float,
) -> list[tuple[int, int, bool]]:
    """推理：原图尺寸，全部滑窗位置（小图 letterbox）。"""
    return build_tile_specs(w, h, tile_size, overlap, allow_upscale=False)


def _overlap_metrics(
    box_a: np.ndarray,
    boxes_b: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    if boxes_b.size == 0:
        return np.zeros(0, dtype=np.float32), np.zeros(0, dtype=np.float32)

    xx1 = np.maximum(box_a[0], boxes_b[:, 0])
    yy1 = np.maximum(box_a[1], boxes_b[:, 1])
    xx2 = np.minimum(box_a[2], boxes_b[:, 2])
    yy2 = np.minimum(box_a[3], boxes_b[:, 3])
    inter = np.maximum(0.0, xx2 - xx1) * np.maximum(0.0, yy2 - yy1)

    area_a = max(0.0, (box_a[2] - box_a[0]) * (box_a[3] - box_a[1]))
    area_b = np.maximum(
        0.0, (boxes_b[:, 2] - boxes_b[:, 0]) * (boxes_b[:, 3] - boxes_b[:, 1])
    )
    union = area_a + area_b - inter + 1e-6
    iou = inter / union
    contain = inter / (np.minimum(area_a, area_b) + 1e-6)
    return iou, contain


def _is_duplicate(
    iou: np.ndarray,
    contain: np.ndarray,
    *,
    iou_threshold: float,
    contain_threshold: float,
) -> np.ndarray:
    duplicate = iou >= iou_threshold
    if contain_threshold > 0:
        duplicate = duplicate | (contain >= contain_threshold)
    return duplicate


def _box_on_tile_edge(
    xyxy_tile: np.ndarray,
    *,
    x0: int,
    y0: int,
    img_w: int,
    img_h: int,
    tile_size: int,
    edge_margin: float,
) -> np.ndarray:
    """判断 tile 坐标系下各框是否贴 tile 裁切边（不含原图边）。"""
    n = len(xyxy_tile)
    if edge_margin <= 0 or n == 0:
        return np.zeros(n, dtype=bool)

    sx1, sy1 = max(0, x0), max(0, y0)
    sx2, sy2 = min(img_w, x0 + tile_size), min(img_h, y0 + tile_size)
    dx0, dy0 = sx1 - x0, sy1 - y0
    cx2 = dx0 + (sx2 - sx1)
    cy2 = dy0 + (sy2 - sy1)
    m = float(edge_margin)

    on_edge = np.zeros(n, dtype=bool)
    for i in range(n):
        x1, y1, x2, y2 = xyxy_tile[i]
        if x0 > 0 and x1 <= m:
            on_edge[i] = True
            continue
        if sx2 < img_w and x2 >= cx2 - m:
            on_edge[i] = True
            continue
        if y0 > 0 and y1 <= m:
            on_edge[i] = True
            continue
        if sy2 < img_h and y2 >= cy2 - m:
            on_edge[i] = True
    return on_edge


def _effective_merge_scores(
    scores: np.ndarray,
    on_tile_edge: np.ndarray | None,
    *,
    edge_weight: float,
) -> np.ndarray:
    """NMS 排序用有效得分：边界框 conf × edge_weight，其余不变。"""
    if on_tile_edge is None or edge_weight >= 1.0:
        return scores.astype(np.float64, copy=False)
    w = np.where(on_tile_edge, float(edge_weight), 1.0)
    return scores.astype(np.float64) * w


def merge_tile_detections(
    boxes: np.ndarray,
    scores: np.ndarray,
    classes: np.ndarray,
    *,
    iou_threshold: float = 0.5,
    contain_threshold: float = 0.85,
    class_agnostic: bool = True,
    on_tile_edge: np.ndarray | None = None,
    edge_weight: float = 1.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """合并全部检测结果；贴 tile 裁切边的框在 NMS 排序时 conf × edge_weight。"""
    if boxes.size == 0:
        return boxes, scores, classes

    eff = _effective_merge_scores(scores, on_tile_edge, edge_weight=edge_weight)

    if class_agnostic:
        order = eff.argsort()[::-1]
        keep_indices: list[int] = []
        while order.size:
            i = int(order[0])
            keep_indices.append(i)
            if order.size == 1:
                break
            rest = order[1:]
            iou, contain = _overlap_metrics(boxes[i], boxes[rest])
            duplicate = _is_duplicate(
                iou, contain,
                iou_threshold=iou_threshold,
                contain_threshold=contain_threshold,
            )
            order = rest[~duplicate]
        keep = np.array(keep_indices, dtype=int)
        return boxes[keep], scores[keep], classes[keep]

    keep_indices: list[int] = []
    for cls_id in np.unique(classes.astype(int)):
        mask = classes == cls_id
        cls_boxes = boxes[mask]
        cls_eff = eff[mask]
        idx = np.where(mask)[0]
        order = cls_eff.argsort()[::-1]
        while order.size:
            i = order[0]
            keep_indices.append(int(idx[i]))
            if order.size == 1:
                break
            rest = order[1:]
            iou, contain = _overlap_metrics(cls_boxes[i], cls_boxes[rest])
            duplicate = _is_duplicate(
                iou, contain,
                iou_threshold=iou_threshold,
                contain_threshold=contain_threshold,
            )
            order = rest[~duplicate]

    keep = np.array(sorted(set(keep_indices)), dtype=int)
    return boxes[keep], scores[keep], classes[keep]


def _extract_tile(
    image_bgr: np.ndarray,
    *,
    tile_size: int,
    x0: int,
    y0: int,
    letterbox: bool,
) -> tuple[np.ndarray, int, int, float, float]:
    h, w = image_bgr.shape[:2]
    if letterbox:
        canvas = np.full((tile_size, tile_size, 3), 255, dtype=image_bgr.dtype)
        ch, cw = h, w
        if max(h, w) < tile_size:
            ratio = tile_size / max(h, w)
            cw, ch = int(round(w * ratio)), int(round(h * ratio))
            tile_im = cv2.resize(image_bgr, (cw, ch), interpolation=cv2.INTER_LINEAR)
        else:
            tile_im = image_bgr
            ch, cw = h, w
        dy, dx = (tile_size - ch) // 2, (tile_size - cw) // 2
        canvas[dy : dy + ch, dx : dx + cw] = tile_im
        # letterbox 逆变换：原图坐标 = (canvas坐标 - padding) * scale
        offset_x, offset_y = dx, dy
        scale_x, scale_y = w / cw if cw else 1.0, h / ch if ch else 1.0
        return canvas, offset_x, offset_y, scale_x, scale_y

    tile = np.full((tile_size, tile_size, 3), 255, dtype=image_bgr.dtype)
    sy1, sx1 = max(0, y0), max(0, x0)
    sy2, sx2 = min(h, y0 + tile_size), min(w, x0 + tile_size)
    dy0, dx0 = sy1 - y0, sx1 - x0
    tile[dy0 : dy0 + (sy2 - sy1), dx0 : dx0 + (sx2 - sx1)] = image_bgr[sy1:sy2, sx1:sx2]
    return tile, x0, y0, 1.0, 1.0


def _map_boxes_to_image(
    xyxy_tile: np.ndarray,
    *,
    w: int,
    h: int,
    tile_size: int,
    offset_x: int,
    offset_y: int,
    scale_x: float,
    scale_y: float,
    letterbox: bool,
) -> np.ndarray:
    xyxy = xyxy_tile.copy()
    if letterbox and max(h, w) < tile_size:
        xyxy[:, [0, 2]] = (xyxy[:, [0, 2]] - offset_x) * scale_x
        xyxy[:, [1, 3]] = (xyxy[:, [1, 3]] - offset_y) * scale_y
    else:
        xyxy[:, [0, 2]] += offset_x
        xyxy[:, [1, 3]] += offset_y
    xyxy[:, [0, 2]] = np.clip(xyxy[:, [0, 2]], 0, w)
    xyxy[:, [1, 3]] = np.clip(xyxy[:, [1, 3]], 0, h)
    return xyxy


def tiled_predict(
    model,
    image_bgr: np.ndarray,
    *,
    tile_size: int = 1280,
    overlap: float = 0.25,
    conf: float = 0.1,
    infer_imgsz: int = 1280,
    iou_merge: float = 0.5,
    contain_merge: float = 0.85,
    class_agnostic: bool = True,
    edge_margin: float = 0.0,
    edge_weight: float = 1.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """整图滑窗推理并合并（原图坐标系）。"""
    h, w = image_bgr.shape[:2]
    specs = build_infer_tile_specs(w, h, tile_size, overlap)
    all_boxes: list[np.ndarray] = []
    all_scores: list[np.ndarray] = []
    all_classes: list[np.ndarray] = []
    all_on_edge: list[np.ndarray] = []

    imgsz = int(infer_imgsz or tile_size)
    for x0, y0, letterbox in specs:
        tile, offset_x, offset_y, scale_x, scale_y = _extract_tile(
            image_bgr,
            tile_size=tile_size,
            x0=x0,
            y0=y0,
            letterbox=letterbox,
        )

        r = model.predict(source=tile, imgsz=imgsz, conf=conf, verbose=False)[0]
        if r.boxes is None or len(r.boxes) == 0:
            continue

        xyxy_tile = r.boxes.xyxy.cpu().numpy().copy()
        xyxy = _map_boxes_to_image(
            xyxy_tile,
            w=w,
            h=h,
            tile_size=tile_size,
            offset_x=offset_x,
            offset_y=offset_y,
            scale_x=scale_x,
            scale_y=scale_y,
            letterbox=letterbox,
        )
        tile_scores = r.boxes.conf.cpu().numpy()
        tile_classes = r.boxes.cls.cpu().numpy()
        on_edge = _box_on_tile_edge(
            xyxy_tile,
            x0=x0,
            y0=y0,
            img_w=w,
            img_h=h,
            tile_size=tile_size,
            edge_margin=edge_margin,
        )
        all_boxes.append(xyxy)
        all_scores.append(tile_scores)
        all_classes.append(tile_classes)
        all_on_edge.append(on_edge)

    if not all_boxes:
        return (
            np.zeros((0, 4), dtype=np.float32),
            np.zeros(0, dtype=np.float32),
            np.zeros(0, dtype=np.float32),
        )

    boxes = np.concatenate(all_boxes, 0)
    scores = np.concatenate(all_scores, 0)
    classes = np.concatenate(all_classes, 0)
    on_tile_edge = np.concatenate(all_on_edge, 0) if all_on_edge else None
    return merge_tile_detections(
        boxes,
        scores,
        classes,
        iou_threshold=iou_merge,
        contain_threshold=contain_merge,
        class_agnostic=class_agnostic,
        on_tile_edge=on_tile_edge,
        edge_weight=edge_weight,
    )
