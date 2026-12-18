"""OCR 推理核心子包：仅保留后处理/滑动几何用到的类型。

滑动与双视角推理已迁到 AI 模型服务。
"""

from .types import ArtifactPaths, DualViewConfig, PipelineResult, SlideConfig, TextBox

__all__ = [
    "ArtifactPaths",
    "DualViewConfig",
    "PipelineResult",
    "SlideConfig",
    "TextBox",
]
