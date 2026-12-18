"""PRT 源图纸标注消费（与 DWG 共用 cad_drawing 核心实现）。"""

from dimension_service.prt_drawing.pipeline import (
    PRT_CONFIG_SECTION,
    PrtDrawingPipeline,
    PrtPageResult,
    PrtPipelineResult,
)

__all__ = [
    "PRT_CONFIG_SECTION",
    "PrtDrawingPipeline",
    "PrtPageResult",
    "PrtPipelineResult",
]
