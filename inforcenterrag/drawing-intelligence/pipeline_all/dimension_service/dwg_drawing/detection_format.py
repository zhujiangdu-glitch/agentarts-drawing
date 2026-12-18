"""model API 检测列表格式转换（无可选依赖）。"""

from __future__ import annotations

from typing import Any, Dict, List


def api_detections_to_layout_dets(detections: List[dict]) -> List[Dict[str, Any]]:
    """将 model API 检测项转为 layout 可视化所需结构。"""
    out: List[Dict[str, Any]] = []
    for det in detections:
        bbox = det.get("bbox") or det.get("xyxy") or []
        if len(bbox) < 4:
            continue
        out.append(
            {
                "xyxy": [float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])],
                "confidence": float(det.get("confidence") or 0.0),
                "class_name": str(det.get("label") or det.get("class_name") or ""),
            }
        )
    return out


def api_detections_to_symbol_dets(detections: List[dict]) -> List[Dict[str, Any]]:
    """将 model API 检测项转为 symbol 可视化所需结构。"""
    out: List[Dict[str, Any]] = []
    for i, det in enumerate(detections):
        bbox = det.get("bbox") or det.get("xyxy") or []
        if len(bbox) < 4:
            continue
        out.append(
            {
                "xyxy": [float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])],
                "confidence": float(det.get("confidence") or 0.0),
                "class_name": str(det.get("label") or det.get("class_name") or ""),
                "class_id": i,
            }
        )
    return out
