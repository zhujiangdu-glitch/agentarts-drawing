"""源图纸（DWG / PRT）标注消费 HTTP API 公共实现。"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Type

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field, model_validator

from dimension_service.config import load_config
from dimension_service.dwg_drawing.pipeline import SourceDrawingPipeline
from dimension_service.utils.pdf_convert import guess_upload_suffix, is_pdf_path

logger = logging.getLogger(__name__)


class ExtractPathRequest(BaseModel):
    pdf_path: Optional[str] = Field(None, description="PDF 绝对路径")
    file_path: Optional[str] = Field(None, description="兼容字段，同 pdf_path")
    json_path: str = Field(..., description="CAD 标注 JSON 绝对路径")
    output_dir: Optional[str] = Field(None, description="产物输出目录")
    pages: Optional[List[int]] = Field(None, description="要处理的页码（从 1 开始）")

    @model_validator(mode="after")
    def _require_pdf(self) -> ExtractPathRequest:
        if not self.pdf_path and not self.file_path:
            raise ValueError("pdf_path 或 file_path 必填其一")
        return self

    @property
    def resolved_pdf_path(self) -> str:
        return (self.pdf_path or self.file_path or "").strip()


class ExportRowItem(BaseModel):
    index: int
    region: str
    source: str
    content: str
    vlm_json: str = ""
    summary: str = ""
    confidence: float = 0.0
    artifact_tag: str = ""
    detection_box: str = ""
    dimension_attribute_ids: List[str] = Field(default_factory=list)
    dimension_attributes_zh: str = ""
    dimension_attributes_en: str = ""
    dimension_type: str = ""
    merge_origin: str = Field("", description="cad | symbol | merged")
    class_name: str = ""


class PageExtractResult(BaseModel):
    page_index: int
    image_path: str
    output_dir: str
    elapsed_sec: float
    rows: List[ExportRowItem]
    stats: Dict[str, Any] = Field(default_factory=dict)
    artifact_paths: Dict[str, str] = Field(default_factory=dict)


class ExtractResponse(BaseModel):
    pdf_path: str
    json_path: str
    page_count: int
    elapsed_sec: float
    pages: List[PageExtractResult]
    coordinate: Dict[str, str] = Field(
        default_factory=lambda: {"unit": "pixel", "origin": "top-left", "format": "xyxy"},
    )


@dataclass
class CadDrawingApiSpec:
    prefix: str
    tag: str
    config_section: str
    pipeline_cls: Type[SourceDrawingPipeline]
    default_output_suffix: str
    upload_workdir_prefix: str
    log_label: str


def _rows_to_response(rows: list) -> List[ExportRowItem]:
    return [
        ExportRowItem(
            index=int(r.get("index") or i),
            region=str(r.get("region") or ""),
            source=str(r.get("source") or ""),
            content=str(r.get("content") or ""),
            vlm_json=str(r.get("vlm_json") or ""),
            summary=str(r.get("summary") or ""),
            confidence=float(r.get("confidence") or 0),
            artifact_tag=str(r.get("artifact_tag") or ""),
            detection_box=str(r.get("detection_box") or ""),
            dimension_attribute_ids=list(r.get("dimension_attribute_ids") or []),
            dimension_attributes_zh=str(r.get("dimension_attributes_zh") or ""),
            dimension_attributes_en=str(r.get("dimension_attributes_en") or ""),
            dimension_type=str(r.get("dimension_type") or ""),
            merge_origin=str(r.get("merge_origin") or ""),
            class_name=str(r.get("class_name") or ""),
        )
        for i, r in enumerate(rows, start=1)
    ]


def build_cad_drawing_router(spec: CadDrawingApiSpec) -> APIRouter:
    router = APIRouter(prefix=spec.prefix, tags=[spec.tag])
    _pipeline_local = threading.local()
    _pipeline_init_lock = threading.Lock()
    _config_path: Optional[Path] = None

    def configure(config_path: Path) -> None:
        nonlocal _config_path
        _config_path = config_path

    def _get_pipeline() -> SourceDrawingPipeline:
        pipeline = getattr(_pipeline_local, "pipeline", None)
        if pipeline is None:
            with _pipeline_init_lock:
                pipeline = getattr(_pipeline_local, "pipeline", None)
                if pipeline is None:
                    cfg = load_config(_config_path)
                    pipeline = spec.pipeline_cls(cfg)
                    _pipeline_local.pipeline = pipeline
                    logger.info(
                        "%s 已加载 thread=%s section=%s",
                        spec.pipeline_cls.__name__,
                        threading.current_thread().name,
                        spec.config_section,
                    )
        return pipeline

    def _run_extract(
        pdf_path: Path,
        json_path: Path,
        output_root: Path,
        *,
        pages: Optional[List[int]] = None,
    ) -> ExtractResponse:
        t0 = time.perf_counter()
        pdf_path = pdf_path.expanduser().resolve()
        json_path = json_path.expanduser().resolve()
        output_root = output_root.expanduser().resolve()
        output_root.mkdir(parents=True, exist_ok=True)

        if not pdf_path.is_file():
            raise FileNotFoundError(f"PDF 不存在: {pdf_path}")
        if not json_path.is_file():
            raise FileNotFoundError(f"JSON 不存在: {json_path}")
        if not is_pdf_path(pdf_path):
            raise ValueError(f"需要 PDF 文件: {pdf_path}")

        pipeline = _get_pipeline()
        result = pipeline.run(pdf_path, json_path, output_root, pages=pages)
        page_results: List[PageExtractResult] = []
        for page in result.pages:
            page_out = output_root / f"page_{page.page_index:03d}"
            page_results.append(
                PageExtractResult(
                    page_index=page.page_index,
                    image_path=page.image_path,
                    output_dir=str(page_out),
                    elapsed_sec=0.0,
                    rows=_rows_to_response(page.export_rows),
                    stats=dict(page.stats or {}),
                    artifact_paths=dict(page.artifact_paths or {}),
                )
            )

        elapsed = time.perf_counter() - t0
        if page_results:
            per = elapsed / len(page_results)
            page_results = [p.model_copy(update={"elapsed_sec": per}) for p in page_results]

        timing_parts: List[str] = []
        for page in result.pages:
            timing = dict((page.stats or {}).get("timing") or {})
            if not timing:
                continue
            timing_parts.append(
                f"p{page.page_index}:total={timing.get('page_total_sec', 0):.2f}s "
                f"layout={timing.get('layout_sec', 0):.2f}s "
                f"symbol={timing.get('symbol_sec', 0):.2f}s"
            )
        timing_summary = "; ".join(timing_parts) if timing_parts else "timing=n/a"

        logger.info(
            "%s 消费完成 pdf=%s json=%s pages=%d rows=%d elapsed=%.2fs %s",
            spec.log_label,
            pdf_path,
            json_path,
            len(page_results),
            sum(len(p.rows) for p in page_results),
            elapsed,
            timing_summary,
        )
        return ExtractResponse(
            pdf_path=str(pdf_path),
            json_path=str(json_path),
            page_count=result.page_count,
            elapsed_sec=elapsed,
            pages=page_results,
        )

    @router.post("/extract", response_model=ExtractResponse)
    def extract_by_path(req: ExtractPathRequest) -> ExtractResponse:
        pdf_path = Path(req.resolved_pdf_path)
        json_path = Path(req.json_path)
        if req.output_dir:
            out_root = Path(req.output_dir)
        else:
            out_root = pdf_path.parent / "output" / f"{pdf_path.stem}_{spec.default_output_suffix}"

        logger.info(
            "请求 %s/extract pdf=%s json=%s out=%s pages=%s",
            spec.prefix,
            pdf_path,
            json_path,
            out_root,
            req.pages,
        )
        try:
            return _run_extract(pdf_path, json_path, out_root, pages=req.pages)
        except FileNotFoundError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Exception as e:
            logger.exception("%s 消费失败 pdf=%s json=%s", spec.log_label, pdf_path, json_path)
            raise HTTPException(status_code=500, detail=str(e)) from e

    @router.post("/extract/upload", response_model=ExtractResponse)
    async def extract_by_upload(
        pdf_file: UploadFile = File(..., description="PDF 文件"),
        json_file: UploadFile = File(..., description="CAD 标注 JSON"),
        pages: Optional[str] = Form(None, description="页码逗号分隔，如 1,2,3"),
    ) -> ExtractResponse:
        pdf_bytes = await pdf_file.read()
        json_bytes = await json_file.read()
        pdf_suffix = guess_upload_suffix(pdf_file.filename or "upload.pdf", pdf_bytes)
        if pdf_suffix != ".pdf":
            raise HTTPException(status_code=400, detail=f"pdf_file 须为 PDF，收到: {pdf_suffix}")

        work_id = uuid.uuid4().hex
        cfg = load_config(_config_path)
        work_root = (Path(cfg.base_dir) / "output" / f"{spec.upload_workdir_prefix}_{work_id}").resolve()
        work_root.mkdir(parents=True, exist_ok=True)
        pdf_path = work_root / f"input{pdf_suffix}"
        json_path = work_root / "input.json"
        pdf_path.write_bytes(pdf_bytes)
        json_path.write_bytes(json_bytes)
        output_root = work_root / "output"

        page_list: Optional[List[int]] = None
        if pages and str(pages).strip():
            page_list = []
            for part in str(pages).replace("，", ",").split(","):
                part = part.strip()
                if part:
                    page_list.append(int(part))

        logger.info(
            "请求 %s/extract/upload uuid=%s pdf=%s json_size=%d pages=%s",
            spec.prefix,
            work_id,
            pdf_path,
            len(json_bytes),
            page_list,
        )
        try:
            return await asyncio.to_thread(
                _run_extract,
                pdf_path,
                json_path,
                output_root,
                pages=page_list,
            )
        except FileNotFoundError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Exception as e:
            logger.exception("%s 上传消费失败 uuid=%s", spec.log_label, work_id)
            raise HTTPException(status_code=500, detail=str(e)) from e

    router.configure = configure  # type: ignore[attr-defined]
    return router
