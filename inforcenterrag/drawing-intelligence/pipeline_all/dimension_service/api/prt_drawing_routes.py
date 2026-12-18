"""PRT 源图纸标注消费 HTTP API。"""

from __future__ import annotations

from dimension_service.api.cad_drawing_routes import (
    CadDrawingApiSpec,
    ExtractPathRequest,
    ExtractResponse,
    ExportRowItem,
    PageExtractResult,
    build_cad_drawing_router,
)
from dimension_service.prt_drawing.pipeline import PrtDrawingPipeline

PrtExtractPathRequest = ExtractPathRequest
PrtExtractResponse = ExtractResponse
PrtPageExtractResult = PageExtractResult

_spec = CadDrawingApiSpec(
    prefix="/v1/prt-drawing",
    tag="prt-drawing",
    config_section="prt_drawing",
    pipeline_cls=PrtDrawingPipeline,
    default_output_suffix="prt",
    upload_workdir_prefix="prt_upload",
    log_label="PRT",
)

router = build_cad_drawing_router(_spec)
configure_prt_drawing = router.configure
