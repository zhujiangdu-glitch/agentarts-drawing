"""双视角（原图 + 顺时针旋转 90°）结果合并。

职责：
- 将原图与旋转图的 OCR 结果对齐到同一坐标系
- 通过 IoU 配对去重、大吞小合并策略选出最优检测框

在 pipeline 中的位置：
- 在 ``pipeline.py`` 中，原图/旋转图各自完成滑动 OCR 后调用
- 输出合并后的 ``TextBox`` 列表及统计信息

输入输出：
- 输入：原图/旋转图的 Paddle 风格结果字典（rec_texts / rec_polys / rec_scores）
- 输出：合并保留的 TextBox 列表与 dual_merge 统计字典
"""
from __future__ import annotations

from typing import Any, Dict, List, Set, Tuple

import numpy as np

from .geometry import (
    aabb_area,
    box_iou,
    expand_xyxy,
    ioa_small_in_large,
    map_rot_poly_to_orig_xy,
    poly_to_xyxy,
)
from .types import TextBox


# ---------- 结果加载 ----------
def load_aligned_boxes(data: Dict[str, Any], source: str) -> List[TextBox]:
    """从 Paddle 风格结果字典加载 TextBox 列表。

    Args:
        data: 含 rec_texts / rec_polys（或 dt_polys）/ rec_scores 的字典。
        source: 来源标记（orig / rot）。

    Returns:
        解析出的 TextBox 列表。
    """
    texts = data.get("rec_texts") or []
    polys = data.get("rec_polys")
    scores = data.get("rec_scores")
    if polys is None:
        polys = data.get("dt_polys") or []
    if scores is None:
        scores = [0.0] * len(polys)
    if isinstance(scores, np.ndarray):
        scores = scores.tolist()
    n = min(len(texts), len(polys))
    n = min(n, len(scores)) if scores else n
    out: List[TextBox] = []
    for i in range(n):
        poly = np.asarray(polys[i], dtype=np.float32).reshape(-1, 2)
        out.append(
            TextBox(
                poly=poly,
                text=str(texts[i]) if i < len(texts) else "",
                rec_score=float(scores[i]) if i < len(scores) else 0.0,
                source=source,
            )
        )
    return out


# ---------- IoU 配对去重 ----------
def suppress_similar_pairs_by_iou(
    boxes_o: List[TextBox],
    boxes_r: List[TextBox],
    xy_o: List[Tuple[float, float, float, float]],
    xy_r: List[Tuple[float, float, float, float]],
    iou_thresh: float,
) -> Tuple[Set[int], Set[int], int]:
    """抑制原图与旋转图中 IoU 高度重叠的配对框，保留分数较高的一侧。

    Args:
        boxes_o: 原图 TextBox 列表。
        boxes_r: 旋转图 TextBox 列表（已映射到原图坐标）。
        xy_o: 原图各框 AABB 列表。
        xy_r: 旋转图各框 AABB 列表（原图坐标系）。
        iou_thresh: IoU 配对阈值。

    Returns:
        被抑制的原图索引集合、旋转图索引集合、成功合并的配对数。
    """
    suppressed_o: Set[int] = set()
    suppressed_r: Set[int] = set()
    pairs: List[Tuple[float, int, int]] = []
    for i in range(len(boxes_o)):
        for j in range(len(boxes_r)):
            iou = box_iou(xy_o[i], xy_r[j])
            if iou >= iou_thresh:
                pairs.append((iou, i, j))
    # 高 IoU 配对优先处理，避免低质量配对抢占
    pairs.sort(reverse=True)
    n_merged = 0
    for _iou, i, j in pairs:
        if i in suppressed_o or j in suppressed_r:
            continue
        if boxes_o[i].rec_score >= boxes_r[j].rec_score:
            suppressed_r.add(j)
        else:
            suppressed_o.add(i)
        n_merged += 1
    return suppressed_o, suppressed_r, n_merged


# ---------- 双视角合并主流程 ----------
def merge_orig_rot_by_rec_score(
    data_orig: Dict[str, Any],
    data_rot: Dict[str, Any],
    *,
    H_orig: int,
    large_pad: float = 4.0,
    cover_frac: float = 0.72,
    min_contained: int = 1,
    rec_high: float = 0.8,
    iou_thresh: float = 0.5,
) -> Tuple[List[TextBox], Dict[str, Any]]:
    """合并原图与旋转图的 OCR 结果。

    旋转图结果在函数内映射到原图坐标系，再执行 IoU 配对去重与大吞小合并。

    Args:
        data_orig: 原图滑动合并后的 Paddle 风格结果字典。
        data_rot: 旋转全图滑动合并后的结果字典（旋转坐标系）。
        H_orig: 原图高度，用于旋转坐标逆变换。
        large_pad: 大框 AABB 外扩像素。
        cover_frac: 小框被大框包含的面积比例阈值。
        min_contained: 触发大吞小所需最少被包含小框数。
        rec_high: 高置信度大框优先保留阈值（当前用于统计记录）。
        iou_thresh: 同位置框 IoU 去重阈值。

    Returns:
        合并保留的 TextBox 列表与 dual_merge 统计字典。
    """
    boxes_o = load_aligned_boxes(data_orig, "orig")
    boxes_r_raw = load_aligned_boxes(data_rot, "rot")
    # 旋转坐标 → 原图坐标
    boxes_r: List[TextBox] = []
    for b in boxes_r_raw:
        mapped = map_rot_poly_to_orig_xy(b.poly, H_orig)
        boxes_r.append(
            TextBox(poly=mapped, text=b.text, rec_score=b.rec_score, source="rot")
        )
    xy_o = [poly_to_xyxy(b.poly) for b in boxes_o]
    xy_r = [poly_to_xyxy(b.poly) for b in boxes_r]

    suppressed_o, suppressed_r, iou_pair_wins = suppress_similar_pairs_by_iou(
        boxes_o, boxes_r, xy_o, xy_r, iou_thresh
    )

    # 收集大吞小候选：原图大框吞旋转小框 / 旋转大框吞原图小框
    candidates: List[Tuple[str, int, Tuple[int, ...], int, float]] = []
    for i in range(len(boxes_o)):
        if i in suppressed_o:
            continue
        lo = expand_xyxy(xy_o[i], large_pad)
        contained_r = tuple(
            j
            for j in range(len(boxes_r))
            if j not in suppressed_r
            and ioa_small_in_large(lo, xy_r[j]) >= cover_frac
            and box_iou(xy_o[i], xy_r[j]) < iou_thresh  # 非简单重叠配对
        )
        if len(contained_r) < min_contained:
            continue
        s_o = boxes_o[i].rec_score
        mean_r = float(np.mean([boxes_r[j].rec_score for j in contained_r]))
        side = "orig_win" if s_o >= mean_r else "orig_lose"
        candidates.append((side, i, contained_r, len(contained_r), aabb_area(xy_o[i])))
    for j in range(len(boxes_r)):
        if j in suppressed_r:
            continue
        lr = expand_xyxy(xy_r[j], large_pad)
        contained_o = tuple(
            i
            for i in range(len(boxes_o))
            if i not in suppressed_o
            and ioa_small_in_large(lr, xy_o[i]) >= cover_frac
            and box_iou(xy_o[i], xy_r[j]) < iou_thresh
        )
        if len(contained_o) < min_contained:
            continue
        s_r = boxes_r[j].rec_score
        mean_o = float(np.mean([boxes_o[i].rec_score for i in contained_o]))
        side = "rot_win" if s_r >= mean_o else "rot_lose"
        candidates.append((side, j, contained_o, len(contained_o), aabb_area(xy_r[j])))
    # 被包含小框数多、面积大者优先处理
    candidates.sort(key=lambda t: (-t[3], -t[4]))

    big_orig_wins = big_rot_wins = small_orig_wins = small_rot_wins = 0
    for side, i_large, small_idxs, _n, _a in candidates:
        if side == "orig_win":
            if i_large in suppressed_o or any(j in suppressed_r for j in small_idxs):
                continue
            for j in small_idxs:
                suppressed_r.add(j)
            big_orig_wins += 1
        elif side == "orig_lose":
            if i_large in suppressed_o or any(j in suppressed_r for j in small_idxs):
                continue
            suppressed_o.add(i_large)
            small_rot_wins += 1
        elif side == "rot_win":
            if i_large in suppressed_r or any(i in suppressed_o for i in small_idxs):
                continue
            for i in small_idxs:
                suppressed_o.add(i)
            big_rot_wins += 1
        elif side == "rot_lose":
            if i_large in suppressed_r or any(i in suppressed_o for i in small_idxs):
                continue
            suppressed_r.add(i_large)
            small_orig_wins += 1

    kept: List[TextBox] = []
    for i, b in enumerate(boxes_o):
        if i not in suppressed_o:
            kept.append(b)
    for j, b in enumerate(boxes_r):
        if j not in suppressed_r:
            kept.append(b)

    stats: Dict[str, Any] = {
        "n_orig": len(boxes_o),
        "n_rot": len(boxes_r),
        "kept_total": len(kept),
        "suppressed_orig": len(suppressed_o),
        "suppressed_rot": len(suppressed_r),
        "big_orig_wins": big_orig_wins,
        "big_rot_wins": big_rot_wins,
        "small_orig_wins": small_orig_wins,
        "small_rot_wins": small_rot_wins,
        "iou_thresh": iou_thresh,
        "iou_pair_dedup": iou_pair_wins,
        "min_contained": min_contained,
        "rec_high": rec_high,
        "large_pad": large_pad,
        "cover_frac": cover_frac,
    }
    return kept, stats
