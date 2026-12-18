"""OCR 模块对外入口：推理（滑动切分 + 双视角合并）与后处理。

职责：
- 暴露 ``OcrEngine`` 服务类、配置构建与后处理函数
- 聚合 ``core`` 子包中的滑动/双视角推理能力

在整体 pipeline 中的位置：
- 上游：版面检测 / 符号检测等模块输出的掩码图或 ROI 图
- 本模块：PaddleOCR 推理 → ``postprocess_ocr_results`` 文本纠错与框去重
- 下游：尺寸识别、审核等业务模块消费 ``OcrPipelineResult``

输入输出：
- 输入：图像路径 + YAML/字典配置（``build_ocr_engine_config``）
- 输出：``OcrRawResult``（仅推理）或 ``OcrPipelineResult``（推理 + 后处理）
"""

from .config import OcrEngineConfig, build_ocr_engine_config
from .core.types import DualViewConfig, SlideConfig
from .postprocess import postprocess_ocr_results

try:
    from .engine import OcrEngine
except ImportError:  # paddleocr / paddlex 未安装时仍可使用后处理
    OcrEngine = None  # type: ignore[misc, assignment]

__all__ = [
    "DualViewConfig",
    "OcrEngine",
    "OcrEngineConfig",
    "SlideConfig",
    "build_ocr_engine_config",
    "postprocess_ocr_results",
]
