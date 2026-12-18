"""多区域投票方向判定（纯逻辑，无 Paddle / HTTP 依赖）。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple

from orientation_service.constants import TIE_DEGS, VALID_DEGS


def box_area(box: List[float]) -> float:
    return abs(box[2] - box[0]) * abs(box[3] - box[1])


def clamp_box(box: List[float], w: int, h: int, pad: int) -> Tuple[int, int, int, int]:
    x1, y1, x2, y2 = box
    x1 = max(0, int(x1) - pad)
    y1 = max(0, int(y1) - pad)
    x2 = min(w, int(x2) + pad)
    y2 = min(h, int(y2) + pad)
    if x2 <= x1 or y2 <= y1:
        return 0, 0, 0, 0
    return x1, y1, x2, y2


def collect_vote_slices(
    layout_resp: Dict[str, Any],
    img_w: int,
    img_h: int,
    *,
    top_k: int,
    vote_labels: Set[str],
) -> Tuple[List[dict], int]:
    """返回 (面积 top-K 的 table/note, table/note 总数)。"""
    page_area = max(1.0, float(img_w * img_h))
    cands: List[dict] = []
    for det in layout_resp.get("detections") or []:
        lab = str(det.get("label") or det.get("class_name") or "").strip().lower()
        if lab not in vote_labels:
            continue
        bbox = det.get("bbox") or det.get("xyxy") or []
        if len(bbox) < 4:
            continue
        box = [float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])]
        area = box_area(box)
        cands.append(
            {
                "label": lab,
                "bbox": box,
                "area": area,
                "area_ratio": round(area / page_area, 4),
                "det_conf": float(det.get("confidence") or det.get("score") or 0),
            }
        )
    cands.sort(key=lambda x: x["area"], reverse=True)
    return cands[: max(0, top_k)], len(cands)


def vote_by_pred_deg(slice_preds: List[dict]) -> Tuple[int, Dict[str, int], bool]:
    """按预测方向计票。返回 (预测角度, 四向票数, 是否触发并列优先级)。"""
    counts = {d: 0 for d in VALID_DEGS}
    for sp in slice_preds:
        deg = sp.get("pred_deg")
        if deg in counts:
            counts[deg] += 1
    best = max(counts.values())
    tied = [d for d in TIE_DEGS if counts[d] == best]
    winner = tied[0] if tied else 0
    return winner, {str(k): int(v) for k, v in counts.items()}, len(tied) > 1


def image_size_from_layout(layout_resp: Dict[str, Any], fallback_w: int, fallback_h: int) -> Tuple[int, int]:
    meta = layout_resp.get("meta") or {}
    w, h = meta.get("image_width"), meta.get("image_height")
    if w and h:
        return int(w), int(h)
    return fallback_w, fallback_h
