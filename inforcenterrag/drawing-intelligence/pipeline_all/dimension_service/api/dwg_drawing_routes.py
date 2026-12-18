"""DWG 源图纸标注消费 HTTP API。"""

from __future__ import annotations

from dimension_service.api.cad_drawing_routes import (
    CadDrawingApiSpec,
    ExtractPathRequest,
    ExtractResponse,
    ExportRowItem,
    PageExtractResult,
    build_cad_drawing_router,
)
from dimension_service.dwg_drawing.pipeline import DwgDrawingPipeline

DwgExtractPathRequest = ExtractPathRequest
DwgExtractResponse = ExtractResponse
DwgPageExtractResult = PageExtractResult
ExportRowItem = ExportRowItem

_spec = CadDrawingApiSpec(
    prefix="/v1/dwg-drawing",
    tag="dwg-drawing",
    config_section="dwg_drawing",
    pipeline_cls=DwgDrawingPipeline,
    default_output_suffix="dwg",
    upload_workdir_prefix="dwg_upload",
    log_label="DWG",
)

router = build_cad_drawing_router(_spec)
configure_dwg_drawing = router.configure
