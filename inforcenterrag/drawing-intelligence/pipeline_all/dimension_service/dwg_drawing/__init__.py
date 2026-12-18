"""DWG 源图纸标注消费（初版）。

流程：解析 JSON → 大面积过滤 → 同坐标合并 → layout 绘图区过滤 → symbol 合并 → 分类 → export_rows。
内部统一像素坐标，原点左上。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

__all__ = [
    "DwgDrawingPipeline",
    "DwgPageResult",
    "DwgPipelineResult",
    "SourceDrawingPipeline",
    "SourcePageResult",
    "SourcePipelineResult",
]

if TYPE_CHECKING:
    from dimension_service.dwg_drawing.pipeline import (
        DwgDrawingPipeline,
        DwgPageResult,
        DwgPipelineResult,
        SourceDrawingPipeline,
        SourcePageResult,
        SourcePipelineResult,
    )


def __getattr__(name: str):
    if name in __all__:
        from dimension_service.dwg_drawing import pipeline as _pipeline

        return getattr(_pipeline, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
