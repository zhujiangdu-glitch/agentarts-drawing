"""PRT 源图纸文本解析编排：CAD 产物 → prt-text 消费 → TextAreaData。"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, Optional, Sequence, Tuple

from drawing_review_service.logging.job_context import job_logger
from drawing_review_service.parse.cad_artifacts import ensure_cad_artifacts
from drawing_review_service.parse.cad_source_client import CadParseArtifacts, CadSourceServiceError
from drawing_review_service.parse.text_extract_client import call_prt_text_extract_service
from pipeline_shared.text_area import TextAreaData

logger = logging.getLogger(__name__)


def parse_prt_text(
    *,
    prt_path: str | Path,
    work_dir: Path,
    review_cfg: Any,
    cad_art: Optional[CadParseArtifacts] = None,
    prt_model_path: str | Path = "",
    prt_model_paths: Optional[Sequence[str | Path]] = None,
    page_1based: int = 1,
    job_id: str = "",
    job_label: str = "",
) -> Tuple[TextAreaData, Dict[str, str], str]:
    """对 PRT 源文件执行：CAD 解析（可复用）→ 文本四块消费。

    Args:
        prt_path: PRT（2D 主图）源文件路径。
        work_dir: 本任务工作目录（写入 cad_source / text / preview 等）。
        review_cfg: 审图服务配置。
        cad_art: 已有 CAD 解析产物；为 None 时现场确保产物。
        prt_model_path: 单个附属 3D 模型路径（可空）。
        prt_model_paths: 多个附属模型路径（可空）。
        page_1based: 要消费的页码（1-based）。
        job_id: 任务 ID，用于日志关联。
        job_label: 任务展示名，用于日志。

    Returns:
        (text_areas, artifacts, parse_image_path)：四块文本、产物路径字典、预览 PNG（失败则回退 PDF）路径。

    Raises:
        FileNotFoundError: PRT 文件不存在。
        CadSourceServiceError: CAD 产物缺少 text.json 或解析失败。
    """
    log = job_logger(
        __name__,
        job_id=job_id or None,
        job_label=job_label or Path(prt_path).name,
        stage="parse",
        track="text",
    )

    src = Path(prt_path).expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(f"PRT 不存在: {src}")

    cad_out = work_dir / "cad_source"
    if cad_art is None:
        log.info("确保 CAD 解析产物 source=%s", src)
        cad_art = ensure_cad_artifacts(
            cad_out,
            src,
            review_cfg,
            model_path=prt_model_path or None,
            model_paths=prt_model_paths,
            pages=str(page_1based - 1) if page_1based > 1 else None,
            job_label=job_label or src.name,
            source_format="PRT",
        )
    elif not cad_art.text_json_path or not cad_art.text_json_path.is_file():
        raise CadSourceServiceError("CAD 产物缺少 text.json，无法跑文本轨")

    if not cad_art.text_json_path or not cad_art.text_json_path.is_file():
        raise CadSourceServiceError("CAD 解析未产出 text.json")

    text_out = work_dir / "text"
    text_out.mkdir(parents=True, exist_ok=True)

    log.info(
        "调用 text-extract prt-text pdf=%s json=%s",
        cad_art.pdf_path,
        cad_art.text_json_path,
    )
    text_areas, artifacts = call_prt_text_extract_service(
        review_cfg,
        str(cad_art.pdf_path),
        str(cad_art.text_json_path),
        text_out,
        pages=[page_1based],
        job_id=job_id,
        job_label=job_label,
    )

    # 前端 <img> 无法渲染 .prt / 直接挂 PDF 也不稳；光栅化 CAD PDF 作预览图
    preview_dir = work_dir / "preview"
    preview_dir.mkdir(parents=True, exist_ok=True)
    preview_png = preview_dir / f"page_{page_1based:03d}.png"
    try:
        from drawing_review_service.parse.input_resolver import rasterize_pdf_page

        dpi = int(getattr(review_cfg, "text_raster_dpi", 150) or 150)
        rasterize_pdf_page(cad_art.pdf_path, page_1based - 1, preview_png, dpi=dpi)
        parse_image_path = str(preview_png.resolve())
    except Exception as exc:
        log.warning("PRT 预览光栅化失败，回退 PDF path=%s err=%s", cad_art.pdf_path, exc)
        parse_image_path = str(cad_art.pdf_path)

    artifacts.update({
        "text_output_dir": str(text_out),
        "cad_parse_job_id": cad_art.parse_job_id,
        "cad_source_dir": str(cad_out),
        "cad_pdf_path": str(cad_art.pdf_path),
        "cad_text_json": str(cad_art.text_json_path),
        "cad_source_format": cad_art.source_format,
        "cad_elapsed_sec": str(float(getattr(cad_art, "elapsed_sec", 0) or 0)),
        "parse_image_path": parse_image_path,
        "image_path": parse_image_path,
        "preview_png": parse_image_path if parse_image_path.endswith(".png") else "",
    })
    log.info(
        "PRT 文本消费完成 title=%d bom=%d rev=%d add=%d tech=%d",
        len(text_areas.title_block),
        len(text_areas.bom),
        len(text_areas.revisions),
        len(text_areas.additional_block or []),
        len(text_areas.technical_requirements or []),
    )
    return text_areas, artifacts, parse_image_path
