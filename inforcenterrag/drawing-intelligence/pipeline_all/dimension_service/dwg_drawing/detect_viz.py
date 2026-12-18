"""源图纸消费：版面 / 特殊标注检测框可视化落盘。"""

from __future__ import annotations

from pathlib import Path
from typing import List

import cv2

from dimension_service.dwg_drawing.detection_format import (
    api_detections_to_layout_dets,
    api_detections_to_symbol_dets,
)


def save_layout_detection_viz(
    image_path: str | Path,
    detections: List[dict],
    out_path: str | Path,
    *,
    line_width: int = 2,
) -> str:
    """保存版面检测框可视化图，返回绝对路径。"""
    from dimension_service.modules.layout_detection.detector import save_layout_bbox_from_detections

    path = Path(out_path).expanduser().resolve()
    dets = api_detections_to_layout_dets(detections)
    save_layout_bbox_from_detections(
        str(image_path),
        dets,
        str(path),
        line_width=line_width,
    )
    return str(path)


def save_symbol_detection_viz(
    image_path: str | Path,
    detections: List[dict],
    out_path: str | Path,
    *,
    line_width: int = 2,
    font_size: int = 16,
) -> str:
    """保存特殊标注检测框可视化图，返回绝对路径。"""
    from dimension_service.modules.symbol_detection.viz import plot_detection_boxes

    path = Path(out_path).expanduser().resolve()
    img_path = Path(image_path).expanduser().resolve()
    img_bgr = cv2.imread(str(img_path), cv2.IMREAD_COLOR)
    if img_bgr is None:
        raise FileNotFoundError(f"无法读取图像: {img_path}")
    dets = api_detections_to_symbol_dets(detections)
    plot_detection_boxes(
        img_bgr,
        dets,
        {},
        str(path),
        line_width=line_width,
        font_size=font_size,
    )
    return str(path)
