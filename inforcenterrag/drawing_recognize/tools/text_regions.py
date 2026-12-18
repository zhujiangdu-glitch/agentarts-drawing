"""文本四块提取。直接调用 text_extract_service，不创建审图任务。"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from langchain_core.tools import tool

import drawing_recognize.config  # 写入算力服务地址和文本 VLM 地址
from drawing_recognize.paths import PDF_DPI, data_dir, ensure_pipeline_all, resolve_under_data, to_data_relative
from drawing_recognize.schemas.page_result import build_parse_payload


def extract_text_regions_page(
    file_path: str,
    page: int = 1,
    *,
    work_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """抽取一页的标题栏、变更栏、明细表、技术要求。

    返回值可直接作为 ``GET /parse`` 正文。``pipeline_status`` 为流水线原始状态
    （``done`` / ``failed``），供任务层映射成页面前端轮询用的 ``DONE`` / ``FAILED``。
    """
    ensure_pipeline_all()
    from text_extract_service.config import load_config
    from text_extract_service.pipeline.runner import run_text_extract

    source = resolve_under_data(file_path)

    page_1based = int(page or 1)
    if page_1based < 1:
        raise ValueError(f"页码必须从 1 开始: {page_1based}")

    root = work_root if work_root is not None else data_dir() / "text" / uuid.uuid4().hex
    root.mkdir(parents=True, exist_ok=True)
    is_pdf = source.suffix.lower() == ".pdf"
    result = run_text_extract(
        load_config(),
        str(source),
        root / "output",
        job_id=root.name,
        job_label=source.name,
        raster_dpi=PDF_DPI,
        cad_page_index_0=page_1based - 1 if is_pdf else 0,
    )
    coord = result.get("coord_meta") or {}
    return build_parse_payload(
        page_1based=page_1based,
        source_path=to_data_relative(source),
        source_filename=source.name,
        text_areas=result.get("text_areas") or {},
        page_size=coord.get("page_size") or {},
        text_area_regions=coord.get("text_area_regions") or {},
        parse_warnings=list(result.get("parse_warnings") or []),
        pipeline_status=str(result.get("status") or ""),
        error_message=str(result.get("error_message") or ""),
    )


@tool
def extract_text_regions(file_path: str, page: int = 1) -> Dict[str, Any]:
    """抽取工程图标题栏、变更栏、明细表和技术要求，保留千分比坐标。"""
    return extract_text_regions_page(file_path, page=page)
