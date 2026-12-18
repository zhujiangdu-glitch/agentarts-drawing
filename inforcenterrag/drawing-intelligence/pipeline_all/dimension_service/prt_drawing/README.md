"""源图纸标注消费（DWG / PRT 共用实现）。

核心逻辑在 ``dimension_service.dwg_drawing``（历史命名保留）：
ingest → layout → symbol → merge → VLM → [OCR 补充] → classify → export_rows。

PRT 与 DWG 的差异**仅通过配置**区分，见 ``default.yaml``：

- ``dwg_drawing:`` → ``/v1/dwg-drawing/extract``（``ocr.enabled: false``）
- ``prt_drawing:`` → ``/v1/prt-drawing/extract``（``ocr.enabled: true``；``discard_symbol_fallback: true``）

用法::

    from dimension_service.prt_drawing import PrtDrawingPipeline

    pipeline = PrtDrawingPipeline()
    result = pipeline.run(pdf_path, dimensions_json_path, output_dir)

无需在此目录重复实现 pipeline 模块。
"""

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
