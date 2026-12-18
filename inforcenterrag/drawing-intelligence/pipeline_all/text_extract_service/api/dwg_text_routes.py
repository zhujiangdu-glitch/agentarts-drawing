"""DWG 文本区域消费 HTTP API（对齐 dimension_service/dwg_drawing）。"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, model_validator

from pipeline_shared.text_area import TextAreaData
from text_extract_service.config import build_layout_api_dict, load_config
from text_extract_service.dwg_text.pipeline import dwg_text_config_from_service_cfg, run_dwg_text_extract
from text_extract_service.pipeline.runner import _merged_to_text_areas

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/dwg-text", tags=["dwg-text"])


class DwgTextExtractPathRequest(BaseModel):
    pdf_path: Optional[str] = Field(None, description="对齐 PDF 绝对路径")
    file_path: Optional[str] = Field(None, description="兼容字段，同 pdf_path")
    json_path: str = Field(..., description="CAD text.json 绝对路径")
    output_dir: Optional[str] = Field(None, description="产物目录")
    pages: Optional[List[int]] = Field(None, description="页码（从 1 开始）；省略则第 1 页")
    job_id: str = ""
    job_label: str = ""

    @model_validator(mode="after")
    def _require_pdf(self) -> DwgTextExtractPathRequest:
        if not self.pdf_path and not self.file_path:
            raise ValueError("pdf_path 或 file_path 必填其一")
        return self

    @property
    def resolved_pdf_path(self) -> str:
        return (self.pdf_path or self.file_path or "").strip()


class DwgTextPageResult(BaseModel):
    page_index: int
    merged_path: str
    output_dir: str
    elapsed_sec: float
    text_areas: Dict[str, Any] = Field(default_factory=dict)
    stats: Dict[str, Any] = Field(default_factory=dict)
    artifacts: Dict[str, str] = Field(default_factory=dict)


class DwgTextExtractResponse(BaseModel):
    pdf_path: str
    json_path: str
    page_count: int
    elapsed_sec: float
    pages: List[DwgTextPageResult]
    text_areas: Dict[str, Any] = Field(default_factory=dict)
    artifacts: Dict[str, str] = Field(default_factory=dict)


def _run_extract(
    pdf_path: Path,
    json_path: Path,
    out_root: Path,
    *,
    pages: Optional[List[int]] = None,
    job_id: str = "",
    job_label: str = "",
) -> DwgTextExtractResponse:
    if not pdf_path.is_file():
        raise FileNotFoundError(f"PDF 不存在: {pdf_path}")
    if not json_path.is_file():
        raise FileNotFoundError(f"text.json 不存在: {json_path}")

    cfg = load_config()
    dwg_cfg = dwg_text_config_from_service_cfg(cfg)
    layout_api = build_layout_api_dict(cfg)
    page_list = pages or [1]
    t0 = time.perf_counter()
    page_results: List[DwgTextPageResult] = []
    merged_text_areas: Optional[TextAreaData] = None
    all_artifacts: Dict[str, str] = {}

    for page_1 in page_list:
        page_out = out_root / f"page_{page_1:03d}"
        doc = run_dwg_text_extract(
            pdf_path,
            json_path,
            page_out,
            page_1based=page_1,
            cfg=dwg_cfg,
            job_id=job_id,
            job_label=job_label,
            layout_api=layout_api,
        )
        ta = _merged_to_text_areas(doc.get("merged") or {})
        merged_text_areas = ta
        arts = dict(doc.get("artifacts") or {})
        all_artifacts.update(arts)
        page_results.append(
            DwgTextPageResult(
                page_index=int(doc.get("page_index") or page_1 - 1),
                merged_path=str(doc.get("merged_path") or ""),
                output_dir=str(doc.get("output_dir") or page_out),
                elapsed_sec=float(doc.get("elapsed_sec") or 0),
                text_areas=ta.to_dict(),
                stats=dict(doc.get("stats") or {}),
                artifacts=arts,
            )
        )

    elapsed = round(time.perf_counter() - t0, 3)
    return DwgTextExtractResponse(
        pdf_path=str(pdf_path),
        json_path=str(json_path),
        page_count=len(page_results),
        elapsed_sec=elapsed,
        pages=page_results,
        text_areas=(merged_text_areas.to_dict() if merged_text_areas else {}),
        artifacts=all_artifacts,
    )


@router.post("/extract", response_model=DwgTextExtractResponse)
def extract_by_path(req: DwgTextExtractPathRequest) -> DwgTextExtractResponse:
    pdf_path = Path(req.resolved_pdf_path)
    json_path = Path(req.json_path)
    if req.output_dir:
        out_root = Path(req.output_dir)
    else:
        out_root = pdf_path.parent / "output" / f"{pdf_path.stem}_dwg_text"

    logger.info(
        "请求 /v1/dwg-text/extract pdf=%s json=%s out=%s pages=%s",
        pdf_path,
        json_path,
        out_root,
        req.pages,
    )
    try:
        return _run_extract(
            pdf_path,
            json_path,
            out_root,
            pages=req.pages,
            job_id=req.job_id,
            job_label=req.job_label,
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.exception("DWG 文本消费失败 pdf=%s json=%s", pdf_path, json_path)
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/extract/async")
async def extract_by_path_async(req: DwgTextExtractPathRequest) -> DwgTextExtractResponse:
    return await asyncio.to_thread(
        extract_by_path,
        req,
    )
