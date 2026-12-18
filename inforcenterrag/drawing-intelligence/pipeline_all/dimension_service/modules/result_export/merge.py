"""多源结果合并。

职责：
    汇总 VLM 有效识别目标，并按 IoU 重叠比例过滤与 YOLO 区域重叠的 OCR 行，
    避免同一符号被 OCR 与 VLM 重复输出。

在 pipeline 中的位置：
    VLM + OCR 并行完成后、build_export_rows 排序导出之前。
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from dimension_service.modules.vlm import VlmResult


def intersection_area(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2) -> float:
    """计算两个轴对齐矩形的交集面积。

    Args:
        ax1, ay1, ax2, ay2: 矩形 A 的左上、右下坐标。
        bx1, by1, bx2, by2: 矩形 B 的左上、右下坐标。

    Returns:
        交集面积；无重叠时返回 0.0。
    """
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    return float((ix2 - ix1) * (iy2 - iy1))


def ocr_overlap_valid_targets(
    ocr_box,
    valid_xyxy_list,
    *,
    ocr_ratio: float = 0.8,
    yolo_ratio: float = 0.9,
) -> bool:
    """判断 OCR 框是否与任一 VLM 有效目标有足够重叠，应被过滤。

    满足以下任一条件即视为重复（丢弃 OCR，保留 YOLO/VLM）：
    - 交集 / OCR 框面积 ≥ ocr_ratio
    - 交集 / YOLO 框面积 ≥ yolo_ratio（覆盖 YOLO 框被 OCR 包住的情况）

    Args:
        ocr_box: OCR 检测框 [x1, y1, x2, y2]。
        valid_xyxy_list: VLM 有效目标的 xyxy 列表。
        ocr_ratio: 交集占 OCR 框面积的最小比例阈值。
        yolo_ratio: 交集占 YOLO/VLM 框面积的最小比例阈值。

    Returns:
        True 表示应过滤该 OCR 行。
    """
    x1, y1, x2, y2 = [float(v) for v in ocr_box]
    oa = max(0.0, (x2 - x1) * (y2 - y1))
    if oa <= 0:
        return False
    ocr_thresh = float(ocr_ratio)
    yolo_thresh = float(yolo_ratio)
    for tx1, ty1, tx2, ty2 in valid_xyxy_list:
        inter = intersection_area(x1, y1, x2, y2, tx1, ty1, tx2, ty2)
        if inter <= 0:
            continue
        if ocr_thresh > 0 and inter / oa >= ocr_thresh:
            return True
        ta = max(0.0, (tx2 - tx1) * (ty2 - ty1))
        if ta > 0 and yolo_thresh > 0 and inter / ta >= yolo_thresh:
            return True
    return False


def build_valid_targets(vlm_results: List[VlmResult]) -> tuple[List[Dict[str, Any]], List[tuple]]:
    """从 VLM 结果中提取有效识别目标。

    保留 vlm_out 为 JSON 的条目，以及 HTTP 重试耗尽时 vlm_out 为 ``""`` 的 YOLO 框
    （仅依赖 YOLO 类别分类，content 为空）。``"无"`` 与 None 仍丢弃。

    Args:
        vlm_results: VlmClient.recognize_batch 返回的结果列表。

    Returns:
        ``(valid_targets, valid_xyxy_list)`` 元组；前者为含 vlm 字典的完整记录，
        后者为对应检测框坐标列表（供 OCR 重叠过滤）。
    """
    valid_xyxy_list: List[tuple] = []
    valid_targets: List[Dict[str, Any]] = []
    for row in vlm_results:
        vlm_out = row.vlm_out
        if vlm_out is None or vlm_out == "无":
            continue
        x1, y1, x2, y2 = row.job.xyxy
        valid_xyxy_list.append((x1, y1, x2, y2))
        if vlm_out == "":
            vlm_payload: Dict[str, Any] = {}
        else:
            vlm_payload = json.loads(vlm_out)
        valid_targets.append(
            {
                "xyxy": row.job.xyxy,
                "class_name": row.job.det.get("class_name"),
                "confidence": float(row.job.det.get("confidence", 0)),
                "vlm": vlm_payload,
                "vlm_summary": row.vlm_summary,
            }
        )
    return valid_targets, valid_xyxy_list


def merge_sources(
    vlm_results: List[VlmResult],
    ocr_rows: List[Dict[str, Any]],
    *,
    ocr_filter_overlap_ratio: float = 0.8,
    yolo_filter_overlap_ratio: float = 0.9,
) -> Dict[str, Any]:
    """合并 VLM 与 OCR 两路识别结果。

    OCR 行若与任一 VLM 有效框满足双覆盖率之一则被剔除，避免符号区域重复计数。

    Args:
        vlm_results: VLM 批量识别结果。
        ocr_rows: OCR 后处理产出的行字典列表。
        ocr_filter_overlap_ratio: 交集占 OCR 框面积阈值（0 表示禁用该条件）。
        yolo_filter_overlap_ratio: 交集占 YOLO/VLM 框面积阈值（0 表示禁用该条件）。

    Returns:
        ``{"yolo_vlm": [...], "ocr": [...]}`` 结构的合并字典。
    """
    valid_targets, valid_xyxy_list = build_valid_targets(vlm_results)
    ocr_final_rows: List[Dict[str, Any]] = []
    for row in ocr_rows:
        if ocr_overlap_valid_targets(
            row["box"],
            valid_xyxy_list,
            ocr_ratio=ocr_filter_overlap_ratio,
            yolo_ratio=yolo_filter_overlap_ratio,
        ):
            continue
        ocr_final_rows.append(row)
    return {"yolo_vlm": valid_targets, "ocr": ocr_final_rows}
