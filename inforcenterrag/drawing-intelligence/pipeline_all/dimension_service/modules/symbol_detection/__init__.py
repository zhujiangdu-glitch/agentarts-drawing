"""特殊符号检测模块。

职责：
    在版面遮罩后的图纸上用 YOLO 检测形位公差、孔标注、尺寸等特殊符号区域，
    裁剪局部图并构造 VlmJob 供 VLM 识别。

在 pipeline 中的位置：
    版面检测之后、VLM/OCR 并行识别之前，是 VLM 输入的上游生产者。
"""

from dimension_service.schemas import VlmJob

from .detector import SymbolDetectionResult, SymbolDetector, run_symbol_detection

__all__ = [
    "SymbolDetectionResult",
    "SymbolDetector",
    "VlmJob",
    "run_symbol_detection",
]
