"""DWG 源图纸文本解析编排：CAD 产物 → dwg-text 消费 → TextAreaData。"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from drawing_review_service.logging.job_context import job_logger
from drawing_review_service.parse.cad_artifacts import ensure_cad_artifacts
from drawing_review_service.parse.cad_source_client import CadParseArtifacts, CadSourceServiceError
from drawing_review_service.parse.text_extract_client import call_dwg_text_extract_service
from pipeline_shared.text_area import TextAreaData

logger = logging.getLogger(__name__)


def parse_dwg_text(
    *,
    dwg_path: str | Path,
    work_dir: Path,
    review_cfg: Any,
    cad_art: Optional[CadParseArtifacts] = None,
    page_1based: int = 1,
    job_id: str = "",
    job_label: str = "",
) -> Tuple[TextAreaData, Dict[str, str], str]:
    """对 DWG 源文件执行：CAD 解析（可复用）→ text_coord 文本轨（CAD 平替 OCR）。

    CAD 只提供 ``drawing.pdf`` + ``text.json``；后续 Layout/打标/抽取与 PDF 上传同管线，
    Stage3 用 text.json 字格平替 PaddleOCR。

    Args:
        dwg_path: DWG 源文件路径。
        work_dir: 本任务工作目录（写入 cad_source / text 等产物）。
        review_cfg: 审图服务配置（含 CAD / text-extract 地址等）。
        cad_art: 已有 CAD 解析产物；为 None 时现场确保产物。
        page_1based: 要消费的页码（1-based）。
        job_id: 任务 ID，用于日志关联。
        job_label: 任务展示名，用于日志。

    Returns:
        (text_areas, artifacts, parse_image_path)：四块文本、产物路径字典、预览用图像/PDF 路径。

    Raises:
        FileNotFoundError: DWG 文件不存在。
        CadSourceServiceError: CAD 产物缺少 text.json 或解析失败。
    """
    log = job_logger(
        __name__,
        job_id=job_id or None,
        job_label=job_label or Path(dwg_path).name,
        stage="parse",
        track="text",
    )

    src = Path(dwg_path).expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(f"DWG 不存在: {src}")

    cad_out = work_dir / "cad_source"
    if cad_art is None:
        log.info("确保 CAD 解析产物 source=%s", src)
        cad_art = ensure_cad_artifacts(
            cad_out,
            src,
            review_cfg,
            pages=str(page_1based - 1) if page_1based > 1 else None,
            job_label=job_label or src.name,
        )
    elif not cad_art.text_json_path or not cad_art.text_json_path.is_file():
        raise CadSourceServiceError("CAD 产物缺少 text.json，无法跑文本轨")

    if not cad_art.text_json_path or not cad_art.text_json_path.is_file():
        raise CadSourceServiceError("CAD 解析未产出 text.json")

    text_out = work_dir / "text"
    text_out.mkdir(parents=True, exist_ok=True)

    log.info(
        "调用 text-extract dwg-text pdf=%s json=%s",
        cad_art.pdf_path,
        cad_art.text_json_path,
    )
    text_areas, artifacts = call_dwg_text_extract_service(
        review_cfg,
        str(cad_art.pdf_path),
        str(cad_art.text_json_path),
        text_out,
        pages=[page_1based],
        job_id=job_id,
        job_label=job_label,
    )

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
    })
    log.info(
        "DWG 文本消费完成 title=%d bom=%d rev=%d tech=%d",
        len(text_areas.title_block),
        len(text_areas.bom),
        len(text_areas.revisions),
        len(text_areas.technical_requirements or []),
    )
    return text_areas, artifacts, parse_image_path
