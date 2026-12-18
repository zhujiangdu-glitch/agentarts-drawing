"""PRT 源图纸标注消费 pipeline（配置段 prt_drawing）。"""

from __future__ import annotations

from dimension_service.dwg_drawing.pipeline import (
    SourceDrawingPipeline,
    SourcePageResult,
    SourcePipelineResult,
)

PRT_CONFIG_SECTION = "prt_drawing"


class PrtDrawingPipeline(SourceDrawingPipeline):
    CONFIG_SECTION = PRT_CONFIG_SECTION


PrtPageResult = SourcePageResult
PrtPipelineResult = SourcePipelineResult
