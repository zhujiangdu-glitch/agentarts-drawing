"""版面区域检测模块。

基于 RT-DETR 检测工程图版面区域，将 ROI 外区域涂白，为下游符号检测与 OCR 提供掩码图。
"""

from .detector import LayoutDetector, LayoutResult, run_layout_detection, save_layout_bbox_plot

__all__ = [
    "LayoutDetector",
    "LayoutResult",
    "run_layout_detection",
    "save_layout_bbox_plot",
]
