"""GT 规范实例宇宙（完整性编排 P0）。

从 GT-B LabelMe 生成稳定 ``gt_ann_id``；可选把 OCR 区检小框挂到父标注上。
审核完整性只认本模块产出的 ``gt/instances.json``，不以 pred 为宇宙。
"""

from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional, Sequence, Tuple

# LabelMe 中文粗类 → 程序 attribute_id / 检测粗类（与规则 target 对齐）
CLASS_ZH_TO_ID: Dict[str, str] = {
    "形位公差": "geometric_tolerance",
    "尺寸公差": "dimension_tolerance",
    "叠放公差尺寸": "dimension_tolerance",
    "表面粗糙度": "roughness",
    "孔标注": "hole",
    "复合孔标注": "hole",
    "基准": "datum",
    "剖视图名称": "section_view_name",
    "局部视图名称": "detail_view_name",
    "参考尺寸": "reference_dim",
    "理论正确尺寸": "theoretical_dim",
    "焊缝符号": "weld",
}

# 英文/程序类名兜底
CLASS_ID_ALIASES: Dict[str, str] = {
    "gdt": "geometric_tolerance",
    "dimension": "dimension_tolerance",
    "hole_annotation": "hole",
    "surface_roughness": "roughness",
    "geometric_tolerance": "geometric_tolerance",
    "dimension_tolerance": "dimension_tolerance",
    "roughness": "roughness",
    "hole": "hole",
    "datum": "datum",
}

YOLO_MIRROR_LABELS = frozenset({"yolo", "YOLO", "det", "detection", "目标检测"})
OCR_REGION_LABELS = frozenset({"OCR", "ocr", "text", "文本"})


def normalize_class_id(raw: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    if s in CLASS_ZH_TO_ID:
        return CLASS_ZH_TO_ID[s]
    low = s.lower()
    if low in CLASS_ID_ALIASES:
        return CLASS_ID_ALIASES[low]
    if s in CLASS_ID_ALIASES:
        return CLASS_ID_ALIASES[s]
    return low or s


def bbox_from_points(points: Any) -> Optional[List[float]]:
    if not isinstance(points, (list, tuple)) or len(points) < 2:
        return None
    xs: List[float] = []
    ys: List[float] = []
    for p in points:
        if isinstance(p, (list, tuple)) and len(p) >= 2:
            xs.append(float(p[0]))
            ys.append(float(p[1]))
    if not xs or not ys:
        return None
    return [min(xs), min(ys), max(xs), max(ys)]


def bbox_iou(a: Any, b: Any) -> float:
    if not (isinstance(a, (list, tuple)) and isinstance(b, (list, tuple))):
        return 0.0
    if len(a) < 4 or len(b) < 4:
        return 0.0
    ax1, ay1, ax2, ay2 = map(float, a[:4])
    bx1, by1, bx2, by2 = map(float, b[:4])
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def bbox_containment_ratio(inner: Any, outer: Any) -> float:
    """inner 面积落在 outer 内的比例（用于 OCR 小框挂父标注）。"""
    if not (isinstance(inner, (list, tuple)) and isinstance(outer, (list, tuple))):
        return 0.0
    if len(inner) < 4 or len(outer) < 4:
        return 0.0
    ix1, iy1, ix2, iy2 = map(float, inner[:4])
    ox1, oy1, ox2, oy2 = map(float, outer[:4])
    area = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    if area <= 0:
        return 0.0
    cx1, cy1 = max(ix1, ox1), max(iy1, oy1)
    cx2, cy2 = min(ix2, ox2), min(iy2, oy2)
    inter = max(0.0, cx2 - cx1) * max(0.0, cy2 - cy1)
    return inter / area


def split_ocr_det_labelme(labelme: Dict[str, Any]) -> Dict[str, Any]:
    """拆分混合 OCR 区检 LabelMe：yolo 镜像框 vs OCR 小框。

    返回::
        {
          "yolo_shapes": [...],   # 与 GT-B 应对齐的检测框
          "ocr_shapes": [...],
          "other_shapes": [...],
          "yolo_labelme": {..},   # 仅含 yolo 的 LabelMe（可作 GT-B 候选）
          "meta": {...}
        }
    """
    shapes = list(labelme.get("shapes") or []) if isinstance(labelme, dict) else []
    yolo_shapes: List[Dict[str, Any]] = []
    ocr_shapes: List[Dict[str, Any]] = []
    other_shapes: List[Dict[str, Any]] = []
    for s in shapes:
        if not isinstance(s, dict):
            continue
        lab = str(s.get("label") or "").strip()
        if lab in YOLO_MIRROR_LABELS:
            yolo_shapes.append(s)
        elif lab in OCR_REGION_LABELS:
            ocr_shapes.append(s)
        else:
            # 若直接标了「形位公差」等，也视为检测框
            if lab in CLASS_ZH_TO_ID or normalize_class_id(lab) in CLASS_ID_ALIASES.values():
                yolo_shapes.append(s)
            else:
                other_shapes.append(s)

    def _subset(ss: List[Dict[str, Any]]) -> Dict[str, Any]:
        out = copy.deepcopy(labelme) if isinstance(labelme, dict) else {}
        out["shapes"] = copy.deepcopy(ss)
        return out

    return {
        "yolo_shapes": yolo_shapes,
        "ocr_shapes": ocr_shapes,
        "other_shapes": other_shapes,
        "yolo_labelme": _subset(yolo_shapes),
        "ocr_regions": [
            {
                "gt_ocr_id": f"ocr_{i:04d}",
                "bbox": bbox_from_points(s.get("points")),
                "label": str(s.get("label") or "OCR"),
                "content": str(s.get("description") or ""),
            }
            for i, s in enumerate(ocr_shapes)
            if bbox_from_points(s.get("points"))
        ],
        "meta": {
            "yolo_n": len(yolo_shapes),
            "ocr_n": len(ocr_shapes),
            "other_n": len(other_shapes),
        },
    }


def build_instances_from_gt_b(
    labelme: Dict[str, Any],
    *,
    drawing_id: str = "",
    ocr_regions: Optional[Sequence[Dict[str, Any]]] = None,
    contain_thresh: float = 0.5,
) -> Dict[str, Any]:
    """由 GT-B LabelMe 生成规范实例表。"""
    shapes = list(labelme.get("shapes") or []) if isinstance(labelme, dict) else []
    annotations: List[Dict[str, Any]] = []
    for i, s in enumerate(shapes):
        if not isinstance(s, dict):
            continue
        bb = bbox_from_points(s.get("points"))
        if not bb:
            continue
        class_zh = str(s.get("label") or "").strip()
        class_id = normalize_class_id(class_zh)
        gt_ann_id = f"gtb_{i:04d}"
        annotations.append(
            {
                "gt_ann_id": gt_ann_id,
                "class_zh": class_zh,
                "class_id": class_id,
                "bbox": bb,
                "ocr_regions": [],
                "attributes": s.get("attributes") if isinstance(s.get("attributes"), dict) else {},
            }
        )

    regions = [r for r in (ocr_regions or []) if isinstance(r, dict) and r.get("bbox")]
    unmatched_ocr: List[Dict[str, Any]] = []
    for reg in regions:
        best_i = -1
        best_r = contain_thresh
        for i, ann in enumerate(annotations):
            ratio = bbox_containment_ratio(reg.get("bbox"), ann.get("bbox"))
            if ratio >= best_r:
                best_r = ratio
                best_i = i
        if best_i >= 0:
            annotations[best_i]["ocr_regions"].append(
                {
                    "gt_ocr_id": reg.get("gt_ocr_id") or f"ocr_x_{best_i}",
                    "bbox": reg.get("bbox"),
                    "content": reg.get("content") or "",
                    "containment": round(best_r, 4),
                }
            )
        else:
            unmatched_ocr.append(reg)

    return {
        "drawing_id": drawing_id,
        "image_width": labelme.get("imageWidth"),
        "image_height": labelme.get("imageHeight"),
        "source": "gt_b",
        "annotations": annotations,
        "unmatched_ocr_regions": unmatched_ocr,
        "summary": {
            "annotation_n": len(annotations),
            "ocr_attached_n": sum(len(a.get("ocr_regions") or []) for a in annotations),
            "ocr_unmatched_n": len(unmatched_ocr),
        },
    }


def validate_yolo_mirrors_against_gt_b(
    yolo_shapes: Sequence[Dict[str, Any]],
    gt_b_labelme: Dict[str, Any],
    *,
    iou_thresh: float = 0.9,
) -> Dict[str, Any]:
    """校验 OCR 文件中的 yolo 镜像框是否与 GT-B 对齐。"""
    gt_bbs = []
    for s in gt_b_labelme.get("shapes") or []:
        if isinstance(s, dict):
            bb = bbox_from_points(s.get("points"))
            if bb:
                gt_bbs.append(bb)
    yolo_bbs = []
    for s in yolo_shapes:
        bb = bbox_from_points(s.get("points"))
        if bb:
            yolo_bbs.append(bb)
    matched = 0
    used = set()
    for yb in yolo_bbs:
        for i, gb in enumerate(gt_bbs):
            if i in used:
                continue
            if bbox_iou(yb, gb) >= iou_thresh:
                matched += 1
                used.add(i)
                break
    return {
        "gt_b_n": len(gt_bbs),
        "yolo_n": len(yolo_bbs),
        "matched_n": matched,
        "ok": matched == len(gt_bbs) == len(yolo_bbs) and len(gt_bbs) > 0,
        "warn": matched < max(len(gt_bbs), len(yolo_bbs)),
    }
