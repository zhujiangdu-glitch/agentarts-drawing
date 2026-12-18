"""导出前行排序与 ROI 分区。

职责：
    将合并后的 YOLO/VLM 与 OCR 记录转为统一导出行，按版面 ROI 分区编号，
    并在各区内按距图纸左上角距离排序。

在 pipeline 中的位置：
    merge_sources 之后、save_export_csv / draw_sorted_boxes 之前。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from dimension_service.config import PipelineConfig
from dimension_service.modules.dimension_classify import classify_and_filter_export_rows
from dimension_service.modules.ocr.postprocess import ocr_row_mark_tag

from .format import format_detection_box, vlm_json_content_text, vlm_json_string
from .merge import intersection_area


def sort_key_dist_to_ref_tl(box_xyxy: List[float], ref: tuple[float, float]) -> tuple[float, float, float]:
    """生成按参考点（通常图纸左上角）距离排序的键。

    主键为欧氏距离平方，次键为 y1、x1，保证稳定排序。

    Args:
        box_xyxy: 检测框 [x1, y1, x2, y2]。
        ref: 参考点 (ref_x, ref_y)。

    Returns:
        可用于 sorted(key=...) 的三元组。
    """
    x1, y1 = float(box_xyxy[0]), float(box_xyxy[1])
    dx, dy = x1 - ref[0], y1 - ref[1]
    return (dx * dx + dy * dy, y1, x1)


def drawing_union_top_left(
    layout_dets: Optional[List[Dict[str, Any]]],
    layout_conf: float,
) -> tuple[float, float]:
    """取所有高置信度 drawing 区域的最小左上角作为排序参考点。

    无有效 drawing 检测时回退到 (0, 0)。

    Args:
        layout_dets: 版面检测结果列表。
        layout_conf: 置信度阈值，低于此值的检测忽略。

    Returns:
        参考点 (min_x, min_y)。
    """
    xs, ys = [], []
    for det in layout_dets or []:
        if float(det.get("confidence", 0)) <= layout_conf:
            continue
        if str(det.get("class_name", "")).strip().lower() != "drawing":
            continue
        x1, y1, _, _ = det["xyxy"]
        xs.append(float(x1))
        ys.append(float(y1))
    if not xs:
        return (0.0, 0.0)
    return (min(xs), min(ys))


def layout_interest_rois(
    layout_dets: List[Dict[str, Any]],
    *,
    layout_conf: float,
    roi_classes,
) -> List[Dict[str, Any]]:
    """从版面检测中提取感兴趣的 ROI 区域列表。

    Args:
        layout_dets: 版面检测结果列表。
        layout_conf: 置信度阈值。
        roi_classes: 需纳入分区的类别名集合（如 title_block、drawing 等）。

    Returns:
        按距原点距离排序的 ROI 列表，每项含 kind 与 xyxy。
    """
    rois = []
    for det in layout_dets:
        if float(det.get("confidence", 0)) <= layout_conf:
            continue
        nm = str(det.get("class_name", "")).strip().lower()
        if nm not in roi_classes:
            continue
        rois.append({"kind": nm, "xyxy": list(map(float, det["xyxy"]))})
    origin = (0.0, 0.0)
    rois.sort(key=lambda r: sort_key_dist_to_ref_tl(r["xyxy"], origin))
    return rois


def assign_row_roi_idx(
    box_xyxy: List[float],
    rois: List[Dict[str, Any]],
    *,
    min_cover: float,
) -> int:
    """将单条导出行分配到最匹配的 ROI 索引。

    优先用框中心点落在 ROI 内判定；否则取交集占框面积比例最高且 ≥ min_cover 的 ROI。

    Args:
        box_xyxy: 检测框坐标。
        rois: layout_interest_rois 返回的 ROI 列表。
        min_cover: 交集占比最低阈值，未达则归为区外 (-1)。

    Returns:
        ROI 索引（0-based）；无匹配时返回 -1。
    """
    if not rois:
        return -1
    x1, y1, x2, y2 = map(float, box_xyxy)
    cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0

    def point_in_xyxy(px: float, py: float, xyxy: List[float]) -> bool:
        rx1, ry1, rx2, ry2 = xyxy
        return rx1 <= px <= rx2 and ry1 <= py <= ry2

    # 中心点落入 ROI 则直接归属
    for i, roi in enumerate(rois):
        if point_in_xyxy(cx, cy, roi["xyxy"]):
            return i
    # 回退：按交集占框面积比例匹配
    ba = max(1e-6, (x2 - x1) * (y2 - y1))
    best_i, best = -1, 0.0
    for i, roi in enumerate(rois):
        rx = roi["xyxy"]
        inter = intersection_area(x1, y1, x2, y2, rx[0], rx[1], rx[2], rx[3])
        t = inter / ba
        if t > best:
            best, best_i = t, i
    return best_i if best >= min_cover else -1


def build_export_rows(
    merged: Dict[str, Any],
    layout_dets: Optional[List[Dict[str, Any]]],
    cfg: PipelineConfig,
) -> List[Dict[str, Any]]:
    """将合并结果转为带序号、分区标签的导出行列表。

    流程：展平 yolo_vlm 与 ocr → 属性池分类并过滤 unclassified → 分配 ROI → 区内排序 → 全局编号。

    Args:
        merged: merge_sources 返回的合并字典。
        layout_dets: 版面检测结果，用于 ROI 分区；None 时整图作为 full 区。
        cfg: pipeline 配置，含 layout_conf、roi_classes 等。

    Returns:
        导出行字典列表，含 index、region、source、content 等字段。
    """
    rows: List[Dict[str, Any]] = []
    for item in merged.get("yolo_vlm", []):
        vlm = item.get("vlm") or {}
        cls_name = str(item.get("class_name") or "").strip()
        xyxy = list(map(float, item["xyxy"]))
        rows.append(
            {
                "xyxy": xyxy,
                "source": "YOLO",
                "class_name": cls_name,
                "content": vlm_json_content_text(vlm, cls_name),
                "vlm_json": vlm_json_string(vlm),
                "detection_box": format_detection_box(xyxy),
                "summary": (item.get("vlm_summary") or "").strip(),
                "confidence": float(item.get("confidence", 0)),
            }
        )
    for item in merged.get("ocr", []):
        is_filtered = bool(item.get("filtered"))
        xyxy = list(map(float, item["box"]))
        rows.append(
            {
                "xyxy": xyxy,
                "source": "OCR",
                "content": (item.get("text") or "").strip(),
                "vlm_json": "",
                "detection_box": format_detection_box(xyxy),
                "summary": "",
                "confidence": float(item.get("score", 0)),
                "artifact_filtered": is_filtered,
                "filter_rule": (item.get("filter_rule") or "").strip(),
                "artifact_tag": ocr_row_mark_tag(item),
            }
        )

    if cfg.dimension_classify_enabled:
        rows = classify_and_filter_export_rows(
            rows,
            config_dir=(
                cfg.dimension_classify_config_dir
                or cfg.dimension_classify_pool_path
                or None
            ),
            filter_unclassified=cfg.dimension_classify_filter_unclassified,
        )

    rois = layout_interest_rois(
        layout_dets or [],
        layout_conf=cfg.layout_conf,
        roi_classes=cfg.roi_classes,
    )
    ref_tl = drawing_union_top_left(layout_dets, cfg.layout_conf)

    if not rois:
        # 无 ROI 时整图统一排序编号
        rows.sort(key=lambda r: sort_key_dist_to_ref_tl(r["xyxy"], ref_tl))
        for i, r in enumerate(rows, start=1):
            r["index"] = i
            r["region"] = "full"
        return rows

    for r in rows:
        r["_roi_idx"] = assign_row_roi_idx(
            r["xyxy"], rois, min_cover=cfg.roi_assign_min_cover
        )

    out: List[Dict[str, Any]] = []
    for roi_idx, roi in enumerate(rois):
        group = [r for r in rows if r.get("_roi_idx") == roi_idx]
        group.sort(key=lambda r: sort_key_dist_to_ref_tl(r["xyxy"], ref_tl))
        tag = f"{roi['kind']}#{roi_idx + 1}"
        for r in group:
            r["region"] = tag
            r.pop("_roi_idx", None)
            out.append(r)

    # 未落入任何 ROI 的行归入区外
    outside = [r for r in rows if r.get("_roi_idx") == -1]
    outside.sort(key=lambda r: sort_key_dist_to_ref_tl(r["xyxy"], ref_tl))
    for r in outside:
        r["region"] = cfg.region_outside
        r.pop("_roi_idx", None)
        out.append(r)

    for i, r in enumerate(out, start=1):
        r["index"] = i
    return out
