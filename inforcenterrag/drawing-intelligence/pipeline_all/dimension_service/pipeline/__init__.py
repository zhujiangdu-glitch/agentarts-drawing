"""流程编排子包。

将版面检测、符号检测、OCR、VLM 与结果导出串联为端到端 Pipeline。
"""

from .dimension_pipeline import DimensionExtractionPipeline, PipelineResult

__all__ = ["DimensionExtractionPipeline", "PipelineResult"]
