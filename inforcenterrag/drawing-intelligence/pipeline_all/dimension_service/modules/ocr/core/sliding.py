"""滑动窗口切分 OCR。

职责：
- 对大图按重叠 tile 切分并逐块调用 PaddleOCR
- 将各 tile 检测结果映射回全图坐标并按两阶段策略合并：
  1. IoU NMS（overlap 内重复预测，score 优先）
  2. 跨 tile 嵌套去重（tile 边界截断框 vs 邻 tile 完整框）

在 pipeline 中的位置：
- 被 ``pipeline.py`` 对原图与旋转图各调用一次
- 输出合并后的 ``TextBox`` 列表供双视角模块消费

输入输出：
- 输入：BGR 图像、``SlideConfig``、PaddleOCR 实例
- 输出：NMS 后框列表、原始框列表、模板页对象、tile 坐标列表
"""
from __future__ import annotations

from typing import Any, Dict, List, Set, Tuple

import numpy as np

from .geometry import aabb_area, box_iou, expand_xyxy, ioa_small_in_large, offset_poly, poly_to_xyxy
from .types import SlideConfig, SlideNestedMergeConfig, TextBox


# ---------- tile 切分 ----------
def slide_tile_ranges(h: int, w: int, slide: SlideConfig):
    """生成滑动窗口 tile 的 (x0, y0, x1, y1) 坐标序列。

    未启用滑动或图像长边未超阈值时，仅 yield 整图范围。

    Args:
        h: 图像高度。
        w: 图像宽度。
        slide: 滑动切分配置。

    Yields:
        每个 tile 的左上角与右下角像素坐标。
    """
    if not slide.enabled or max(h, w) <= slide.max_length_thresh:
        yield 0, 0, w, h
        return
    tw = min(slide.clip_length, w)
    th = min(slide.clip_length, h)
    step_x = max(1, int(tw * (1 - slide.overlap)))
    step_y = max(1, int(th * (1 - slide.overlap)))
    xs = list(range(0, w, step_x))
    ys = list(range(0, h, step_y))
    # 确保最右/最下边缘也被 tile 覆盖
    if xs[-1] + tw < w:
        xs.append(w - tw)
    if ys[-1] + th < h:
        ys.append(h - th)
    seen: set[Tuple[int, int]] = set()
    for y0 in ys:
        for x0 in xs:
            y0 = min(y0, max(0, h - th))
            x0 = min(x0, max(0, w - tw))
            key = (x0, y0)
            if key in seen:
                continue
            seen.add(key)
            yield x0, y0, x0 + tw, y0 + th


# ---------- Paddle 结果解析 ----------
def textboxes_from_page(page: Any, source: str, tile: Tuple[int, int, int, int]) -> List[TextBox]:
    """将 PaddleOCR 单页 predict 结果解析为 ``TextBox`` 列表。

    Args:
        page: ``paddle.predict`` 返回的单页结果（dict 或类 dict 对象）。
        source: 来源标记（orig / rot 等）。
        tile: 来源 tile 全图坐标 (x0, y0, x1, y1)。

    Returns:
        解析出的 TextBox 列表。
    """
    if page is None:
        return []
    d = dict(page) if hasattr(page, "keys") else page
    texts = list(d.get("rec_texts") or [])
    polys = d.get("rec_polys") or d.get("dt_polys") or []
    scores = list(d.get("rec_scores") or [])
    n = min(len(texts), len(polys))
    if len(scores) < n:
        scores = scores + [1.0] * (n - len(scores))
    out: List[TextBox] = []
    for i in range(n):
        out.append(
            TextBox(
                poly=np.asarray(polys[i], dtype=np.float32).reshape(-1, 2),
                text=str(texts[i]),
                rec_score=float(scores[i]),
                source=source,
                tile=tile,
            )
        )
    return out


def is_tile_edge_clipped(box: TextBox, edge_eps: float) -> bool:
    """框的某条边是否贴在来源 tile 的裁剪边界上（截断检测）。"""
    if box.tile is None:
        return False
    x1, y1, x2, y2 = poly_to_xyxy(box.poly)
    tx0, ty0, tx1, ty1 = box.tile
    return (
        abs(x1 - tx0) < edge_eps
        or abs(x2 - tx1) < edge_eps
        or abs(y1 - ty0) < edge_eps
        or abs(y2 - ty1) < edge_eps
    )


def _tiles_differ(a: TextBox, b: TextBox) -> bool:
    if a.tile is None or b.tile is None:
        return False
    return a.tile != b.tile


def _pick_nested_winner(large: TextBox, small: TextBox, cfg: SlideNestedMergeConfig) -> TextBox:
    """嵌套配对中选出应保留的框。"""
    small_edge = is_tile_edge_clipped(small, cfg.edge_eps)
    large_edge = is_tile_edge_clipped(large, cfg.edge_eps)
    if small_edge and not large_edge:
        return large
    if large_edge and not small_edge:
        return small

    lt, st = large.text.strip(), small.text.strip()
    if lt and st and (st in lt or lt in st):
        return large if len(lt) >= len(st) else small

    large_xy = poly_to_xyxy(large.poly)
    small_xy = poly_to_xyxy(small.poly)
    return large if aabb_area(large_xy) >= aabb_area(small_xy) else small


# ---------- tile 结果合并 ----------
def slide_merge_textboxes(boxes: List[TextBox], iou_thresh: float) -> List[TextBox]:
    """阶段 1：对 overlap 内高度重叠的重复预测做 IoU NMS。

    按识别分数降序、同分则面积降序遍历，高置信度框优先保留。

    Args:
        boxes: 已映射到全图坐标的 TextBox 列表。
        iou_thresh: IoU 超过此阈值的框视为重复并丢弃。

    Returns:
        去重后的 TextBox 列表。
    """
    order = sorted(boxes, key=lambda b: (-b.rec_score, -aabb_area(poly_to_xyxy(b.poly))))
    kept: List[TextBox] = []
    kept_xy: List[Tuple[float, float, float, float]] = []
    for b in order:
        xy = poly_to_xyxy(b.poly)
        if any(box_iou(xy, k) > iou_thresh for k in kept_xy):
            continue
        kept.append(b)
        kept_xy.append(xy)
    return kept


def slide_merge_nested_textboxes(
    boxes: List[TextBox],
    slide: SlideConfig,
) -> Tuple[List[TextBox], Dict[str, Any]]:
    """阶段 2：跨 tile 嵌套去重（tile 边界截断小框 vs 邻 tile 完整大框）。

    Args:
        boxes: 阶段 1 IoU NMS 后的框列表。
        slide: 滑动切分配置（含 nested_merge 子段）。

    Returns:
        去重后的框列表与 nested_merge 统计字典。
    """
    cfg = slide.nested_merge
    stats: Dict[str, Any] = {
        "enabled": cfg.enabled,
        "total_in": len(boxes),
        "total_suppressed": 0,
        "groups_resolved": 0,
    }
    if not cfg.enabled or len(boxes) < 2:
        stats["total_out"] = len(boxes)
        return boxes, stats

    iou_cap = slide.iou_merge_thresh
    suppressed: Set[int] = set()
    groups_resolved = 0

    large_order = sorted(
        range(len(boxes)),
        key=lambda i: (-aabb_area(poly_to_xyxy(boxes[i].poly)), -boxes[i].rec_score),
    )

    for i in large_order:
        if i in suppressed:
            continue
        large = boxes[i]
        large_xy = poly_to_xyxy(large.poly)
        large_area = aabb_area(large_xy)
        if large_area <= 1e-6:
            continue
        large_exp = expand_xyxy(large_xy, cfg.large_pad)

        contained: List[int] = []
        for j in range(len(boxes)):
            if j == i or j in suppressed:
                continue
            small = boxes[j]
            if not _tiles_differ(large, small):
                continue
            small_xy = poly_to_xyxy(small.poly)
            small_area = aabb_area(small_xy)
            if small_area <= 1e-6 or small_area >= large_area:
                continue
            if large_area / small_area < cfg.min_area_ratio:
                continue
            if box_iou(large_xy, small_xy) >= iou_cap:
                continue
            if ioa_small_in_large(large_exp, small_xy) >= cfg.cover_frac:
                contained.append(j)

        if not contained:
            continue

        for j in contained:
            small = boxes[j]
            if aabb_area(large_xy) >= aabb_area(poly_to_xyxy(small.poly)):
                large_box, small_box = large, small
            else:
                large_box, small_box = small, large
            keep = _pick_nested_winner(large_box, small_box, cfg)
            drop = j if keep is large_box else i
            if drop in suppressed:
                continue
            suppressed.add(drop)

        groups_resolved += 1

    kept = [b for idx, b in enumerate(boxes) if idx not in suppressed]
    stats.update(
        {
            "groups_resolved": groups_resolved,
            "total_suppressed": len(suppressed),
            "total_out": len(kept),
            "cover_frac": cfg.cover_frac,
            "min_area_ratio": cfg.min_area_ratio,
            "edge_eps": cfg.edge_eps,
        }
    )
    return kept, stats


def merge_slide_textboxes(
    boxes: List[TextBox],
    slide: SlideConfig,
) -> Tuple[List[TextBox], Dict[str, Any]]:
    """两阶段切片合并：IoU NMS → 跨 tile 嵌套去重。"""
    after_iou = slide_merge_textboxes(boxes, slide.iou_merge_thresh)
    after_nested, nested_stats = slide_merge_nested_textboxes(after_iou, slide)
    merge_stats = {
        "total_raw": len(boxes),
        "after_iou_merge": len(after_iou),
        "after_nested_merge": len(after_nested),
        "iou_merge_thresh": slide.iou_merge_thresh,
        "nested_merge": nested_stats,
    }
    return after_nested, merge_stats


def run_sliding_ocr_on_image(
    paddle: Any,
    img_bgr: np.ndarray,
    slide: SlideConfig,
    source: str,
) -> Tuple[List[TextBox], List[TextBox], Any, List[Tuple[int, int, int, int]], Dict[str, Any]]:
    """对一张图执行滑动切分 OCR 并合并结果。

    Args:
        paddle: PaddleOCR 实例（需支持 ``predict`` 方法）。
        img_bgr: BGR 格式输入图像。
        slide: 滑动切分配置。
        source: 来源标记，写入每个 TextBox.source。

    Returns:
        五元组：(合并后框, 合并前原始框, 首个非空页模板, tile 坐标列表, 合并统计)。
    """
    h, w = img_bgr.shape[:2]
    tiles = list(slide_tile_ranges(h, w, slide))
    all_boxes: List[TextBox] = []
    template_page: Any = None
    tile_tuple = (0, 0, w, h)
    for x0, y0, x1, y1 in tiles:
        tile_tuple = (x0, y0, x1, y1)
        crop = img_bgr[y0:y1, x0:x1]
        pages = paddle.predict(crop)
        page = pages[0] if pages else None
        if template_page is None and page is not None:
            template_page = page
        for b in textboxes_from_page(page, source, tile_tuple):
            # tile 局部坐标 → 全图坐标
            b.poly = offset_poly(b.poly, x0, y0)
            all_boxes.append(b)
    merged, merge_stats = merge_slide_textboxes(all_boxes, slide)
    return merged, all_boxes, template_page, tiles, merge_stats
