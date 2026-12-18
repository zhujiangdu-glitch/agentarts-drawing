"""PRT 源图纸标注解析编排：CAD 解析 → prt_drawing 消费 → AnnotationRecord。"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from drawing_review_service.logging.job_context import job_logger
from drawing_review_service.models.schemas import AnnotationRecord
from drawing_review_service.parse.cad_artifacts import ensure_cad_artifacts
from drawing_review_service.parse.cad_source_client import (
    CadParseArtifacts,
    CadSourceServiceClient,
    CadSourceServiceError,
    client_from_review_config,
)
from drawing_review_service.parse.dimension_client import DimensionServiceClient, DimensionServiceError
from drawing_review_service.parse.orchestrator import build_annotations_from_rows

logger = logging.getLogger(__name__)


def parse_prt_annotations(
    *,
    prt_path: str | Path,
    work_dir: Path,
    dimension_client: DimensionServiceClient,
    review_cfg: Any,
    cad_client: Optional[CadSourceServiceClient] = None,
    cad_art: Optional[CadParseArtifacts] = None,
    prt_model_path: str | Path = "",
    prt_model_paths: Optional[Sequence[str | Path]] = None,
    page_1based: int = 1,
    job_id: str = "",
    job_label: str = "",
) -> Tuple[List[AnnotationRecord], Dict[str, str], str]:
    """对 PRT 源文件执行：CAD 解析 → 标注消费 → 统一标注列表。

    Args:
        prt_path: PRT（2D 主图）源文件路径。
        work_dir: 本任务工作目录（写入 cad_source / annotations）。
        dimension_client: 尺寸/标注识别服务客户端。
        review_cfg: 审图服务配置。
        cad_client: CAD 解析客户端；为 None 时从 review_cfg 按 PRT 构建。
        cad_art: 已有 CAD 解析产物；为 None 时现场确保产物。
        prt_model_path: 单个附属 3D 模型路径（可空）。
        prt_model_paths: 多个附属模型路径（可空）。
        page_1based: 要消费的页码（1-based）。
        job_id: 任务 ID，用于日志关联。
        job_label: 任务展示名，用于日志。

    Returns:
        (annotations, artifacts, parse_image_path)：统一标注列表、产物路径字典、页预览图路径。

    Raises:
        FileNotFoundError: PRT 文件不存在。
        CadSourceServiceError: 未配置 PRT CAD 服务或解析失败。
        DimensionServiceError: 标注消费失败或未返回任何页。
    """
    log = job_logger(
        __name__,
        job_id=job_id or None,
        job_label=job_label or Path(prt_path).name,
        stage="parse",
        track="annotation",
    )

    src = Path(prt_path).expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(f"PRT 不存在: {src}")

    cad_client = cad_client or client_from_review_config(review_cfg, source_format="PRT")
    if cad_client is None:
        raise CadSourceServiceError("未配置 PRT CAD 解析服务（cad_parse_service.enabled/prt_base_url）")

    cad_out = work_dir / "cad_source"
    cad_out.mkdir(parents=True, exist_ok=True)

    if cad_art is None:
        log.info("确保 CAD 解析产物 source=%s", src)
        cad_art = ensure_cad_artifacts(
            cad_out,
            src,
            review_cfg,
            cad_client=cad_client,
            model_path=prt_model_path or None,
            model_paths=prt_model_paths,
            pages=str(page_1based - 1) if page_1based > 1 else None,
            job_label=job_label or src.name,
            source_format="PRT",
        )
    else:
        log.info("复用已有 CAD 解析产物 job=%s", cad_art.parse_job_id)
    log.info(
        "CAD 解析完成 job=%s pages=%d pdf=%s",
        cad_art.parse_job_id,
        cad_art.page_count,
        cad_art.pdf_path,
    )

    dim_out = work_dir / "annotations"
    dim_out.mkdir(parents=True, exist_ok=True)

    log.info("调用 dimension prt-drawing 消费 pdf=%s json=%s", cad_art.pdf_path, cad_art.dimensions_json_path)
    try:
        doc = dimension_client.extract_prt_by_path(
            cad_art.pdf_path,
            cad_art.dimensions_json_path,
            output_dir=dim_out,
            pages=[page_1based],
            job_id=job_id,
            job_label=job_label,
        )
    except DimensionServiceError:
        raise
    except Exception as e:
        raise DimensionServiceError(f"PRT 标注消费失败: {e}") from e

    pages = doc.get("pages") or []
    if not pages:
        raise DimensionServiceError("PRT 标注消费未返回任何页")

    page = next(
        (p for p in pages if int(p.get("page_index") or 0) == page_1based),
        pages[0],
    )
    rows = [dict(r) for r in (page.get("rows") or []) if isinstance(r, dict)]
    parse_image_path = str(page.get("image_path") or cad_art.pdf_path)

    annotations = build_annotations_from_rows(
        rows,
        image_path=parse_image_path,
        crop_out_dir=dim_out,
    )
    log.info("PRT 标注消费完成 rows=%d annotations=%d", len(rows), len(annotations))

    artifacts: Dict[str, str] = {
        "annotation_output_dir": str(dim_out),
        "cad_parse_job_id": cad_art.parse_job_id,
        "cad_source_dir": str(cad_out),
        "cad_pdf_path": str(cad_art.pdf_path),
        "cad_dimensions_json": str(cad_art.dimensions_json_path),
        "cad_source_format": cad_art.source_format,
        "cad_elapsed_sec": str(float(getattr(cad_art, "elapsed_sec", 0) or 0)),
        "dimension_source_type": "prt",
        "parse_image_path": parse_image_path,
        "image_path": parse_image_path,
        **DimensionServiceClient.page_artifact_meta(doc, page_index=page_1based),
    }
    if cad_art.text_json_path and cad_art.text_json_path.is_file():
        artifacts["cad_text_json"] = str(cad_art.text_json_path)
    model_paths = [
        str(Path(p).expanduser().resolve())
        for p in (list(prt_model_paths or []) + ([prt_model_path] if prt_model_path else []))
        if str(p).strip()
    ]
    if model_paths:
        artifacts["prt_model_paths"] = "|".join(dict.fromkeys(model_paths))
        artifacts["prt_model_path"] = model_paths[0]

    elapsed = doc.get("elapsed_sec")
    if elapsed is not None:
        artifacts["dimension_elapsed_sec"] = str(elapsed)

    return annotations, artifacts, parse_image_path
