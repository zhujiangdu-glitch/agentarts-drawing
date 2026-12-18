"""[SERVICE-SHELL] dimension-service FastAPI（标注信息提取）。

提供健康检查、尺寸识别 REST 与异步任务 ``/v1/jobs``（ARQ，共享磁盘路径）。
Pipeline 实例在首次请求时惰性初始化；配置优先 ``PIPELINE_CONFIG`` / 中央 ``config/dimension-service.yaml``。
对外 /health、/v1/jobs、/v1/dimension/*；gateway 经 ``dimension_client`` 调用（优先 jobs 轮询）。
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml
from fastapi import Depends, FastAPI, File, Form, HTTPException, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, model_validator

# 须在 import dimension_service 之前执行，便于 uvicorn 在未设置 PYTHONPATH 时加载本模块。
_PKG_ROOT = Path(__file__).resolve().parents[2]
_PKG_ROOT_STR = str(_PKG_ROOT)
if _PKG_ROOT_STR not in sys.path:
    sys.path.insert(0, _PKG_ROOT_STR)

from dimension_service.config import load_config
from dimension_service.modules.dimension_classify import get_attribute_types_list
from dimension_service.pipeline import DimensionExtractionPipeline
from dimension_service.api.model_detect import configure_model_detect, router as model_detect_router
from dimension_service.api.dwg_drawing_routes import configure_dwg_drawing, router as dwg_drawing_router
from dimension_service.api.prt_drawing_routes import configure_prt_drawing, router as prt_drawing_router
from dimension_service.utils.logging_setup import ensure_logging_handlers, setup_logging_from_config
from dimension_service.utils.model_api_logging import setup_model_api_logging
from dimension_service.utils.drawing_parse_logging import setup_drawing_parse_logging
from dimension_service.modules.model_runtime import warmup_runtime
from dimension_service.utils.pdf_convert import (
    guess_upload_suffix,
    is_image_path,
    is_pdf_path,
    pdf_raster_policy_from_config,
    pdf_to_images,
)
from pipeline_shared.license_guard import register_license_exception_handler, require_license

logger = logging.getLogger(__name__)

_DEFAULT_CONFIG = Path(__file__).resolve().parents[1] / "config" / "default.yaml"

app = FastAPI(title="尺寸识别服务", version="0.2.0")
register_license_exception_handler(app)
app.include_router(model_detect_router)
app.include_router(dwg_drawing_router)
app.include_router(prt_drawing_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_pipeline_local = threading.local()
_pipeline_init_lock = threading.Lock()
_config_path: Path = _DEFAULT_CONFIG


class ExtractPathRequest(BaseModel):
    """按服务器本地路径发起识别的请求体（支持图片或 PDF）。"""

    file_path: Optional[str] = Field(None, description="输入文件路径（图片或 PDF）")
    image_path: Optional[str] = Field(None, description="兼容旧字段，同 file_path")
    output_dir: Optional[str] = Field(None, description="输出根目录")
    save_artifacts: bool = Field(True, description="是否落盘中间产物与导出文件")
    pages: Optional[List[int]] = Field(
        None,
        description="PDF 要识别的页码（从 1 开始）；省略则处理全部页",
    )

    @model_validator(mode="after")
    def _require_input_path(self) -> ExtractPathRequest:
        if not self.file_path and not self.image_path:
            raise ValueError("file_path 或 image_path 必填其一")
        return self

    @property
    def input_path(self) -> str:
        return (self.file_path or self.image_path or "").strip()


class ExportRowResponse(BaseModel):
    """单条导出记录。"""

    index: int
    region: str
    source: str
    content: str
    vlm_json: str
    summary: str
    confidence: float
    artifact_tag: str
    detection_box: str
    dimension_attribute_ids: List[str] = Field(
        default_factory=list,
        description="命中的尺寸属性 id 列表（可多标签）",
    )
    dimension_attributes_zh: str = Field(
        default="",
        description="尺寸属性中文标签，多个以分号分隔",
    )
    dimension_attributes_en: str = Field(
        default="",
        description="尺寸属性英文标签，多个以分号分隔",
    )
    dimension_type: str = Field(
        default="",
        description="兼容字段：首个中文属性标签",
    )


class PageExtractResult(BaseModel):
    """单页识别结果。"""

    page_index: int = Field(..., description="页码，从 1 开始；单张图片恒为 1")
    image_path: str = Field(..., description="本页实际参与识别的图片路径")
    output_dir: str
    elapsed_sec: float
    rows: List[ExportRowResponse]
    artifact_paths: Dict[str, str]


class DocumentExtractResponse(BaseModel):
    """文档识别统一响应（图片视为 1 页文档）。"""

    source_path: str = Field(
        ...,
        description="原始输入路径（上传接口为 output/<uuid>/input.* ）",
    )
    source_type: str = Field(..., description="`image` 或 `pdf`")
    page_count: int
    elapsed_sec: float
    pages: List[PageExtractResult]


class AttributeTypeItem(BaseModel):
    """单条尺寸类型（与 dimension_types.yaml 及识别结果 id 对齐）。"""

    id: str = Field(..., description="属性 id，对应 rows[].dimension_attribute_ids[]")
    label_zh: str = Field(..., description="中文标签")
    label_en: str = Field(..., description="英文标签")


class AttributeTypesResponse(BaseModel):
    """尺寸类型列表响应。"""

    version: str = Field(..., description="属性池 YAML version 字段")
    count: int = Field(..., description="items 条数")
    items: List[AttributeTypeItem] = Field(..., description="尺寸类型列表（不含 unclassified）")


def _get_pipeline() -> DimensionExtractionPipeline:
    """按工作线程惰性初始化 Pipeline，避免多请求并发共享 OCR/VLM 实例。"""
    pipeline = getattr(_pipeline_local, "pipeline", None)
    if pipeline is None:
        with _pipeline_init_lock:
            pipeline = getattr(_pipeline_local, "pipeline", None)
            if pipeline is None:
                cfg = load_config(_config_path)
                pipeline = DimensionExtractionPipeline(cfg)
                _pipeline_local.pipeline = pipeline
                logger.info("Pipeline 已加载 thread=%s", threading.current_thread().name)
    return pipeline


def _get_config():
    return load_config(_config_path)


def _get_pdf_raster_policy():
    cfg = _get_config()
    return pdf_raster_policy_from_config(getattr(cfg, "raw", None) or {})


def _make_upload_work_root() -> tuple[Path, str]:
    """创建上传任务工作目录：<base_dir>/output/<uuid>/。"""
    cfg = _get_config()
    work_id = uuid.uuid4().hex
    work_root = (Path(cfg.base_dir) / "output" / work_id).resolve()
    work_root.mkdir(parents=True, exist_ok=True)
    logger.info("上传任务目录已创建 uuid=%s work_root=%s", work_id, work_root)
    return work_root, work_id


def _parse_pages_form(pages: Optional[str]) -> Optional[List[int]]:
    if not pages or not str(pages).strip():
        return None
    out: List[int] = []
    for part in str(pages).replace("，", ",").split(","):
        part = part.strip()
        if part:
            out.append(int(part))
    return out or None


def _rows_to_response(rows: list) -> List[ExportRowResponse]:
    return [
        ExportRowResponse(
            index=int(r["index"]),
            region=str(r.get("region", "")),
            source=str(r["source"]),
            content=str(r.get("content", "")),
            vlm_json=str(r.get("vlm_json", "")),
            summary=str(r.get("summary", "")),
            confidence=float(r.get("confidence", 0)),
            artifact_tag=str(r.get("artifact_tag", "")),
            detection_box=str(r.get("detection_box", "")),
            dimension_attribute_ids=list(r.get("dimension_attribute_ids") or []),
            dimension_attributes_zh=str(r.get("dimension_attributes_zh") or ""),
            dimension_attributes_en=str(r.get("dimension_attributes_en") or ""),
            dimension_type=str(r.get("dimension_type") or ""),
        )
        for r in rows
    ]


def _page_result(result, page_index: int) -> PageExtractResult:
    return PageExtractResult(
        page_index=page_index,
        image_path=result.image_path,
        output_dir=result.output_dir,
        elapsed_sec=result.elapsed_sec,
        rows=_rows_to_response(result.export_rows),
        artifact_paths=result.artifact_paths,
    )


def _run_document(
    source_path: Path,
    output_root: Path,
    *,
    save_artifacts: bool,
    pages: Optional[List[int]] = None,
    filename: str = "",
) -> DocumentExtractResponse:
    """对图片或 PDF 执行识别，PDF 先按页转 PNG 再逐页跑 pipeline。"""
    ensure_logging_handlers()
    t_all = time.perf_counter()
    pipeline = _get_pipeline()
    source_path = source_path.expanduser().resolve()
    output_root = output_root.expanduser().resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    display_name = (filename or "").strip() or source_path.name

    logger.info(
        "识别开始 filename=%s source=%s output=%s save_artifacts=%s pages=%s",
        display_name,
        source_path,
        output_root,
        save_artifacts,
        pages,
    )

    if is_pdf_path(source_path):
        convert_dir = output_root / "_pdf_pages"
        pdf_policy = _get_pdf_raster_policy()
        image_paths = pdf_to_images(
            source_path,
            convert_dir,
            policy=pdf_policy,
            pages=pages,
        )
        if not image_paths:
            raise HTTPException(status_code=400, detail="PDF 未产生任何页面图片")

        logger.info(
            "PDF 转图完成 pages=%d target_dpi=%d dir=%s",
            len(image_paths),
            pdf_policy.target_dpi,
            convert_dir,
        )

        page_results: List[PageExtractResult] = []
        for img_path in image_paths:
            # 从文件名 stem_page_001 解析页码
            name = img_path.stem
            if "_page_" in name:
                page_index = int(name.rsplit("_page_", 1)[-1])
            else:
                page_index = len(page_results) + 1
            page_out = output_root / f"page_{page_index:03d}"
            logger.info("识别 PDF 第 %d 页 image=%s", page_index, img_path)
            result = pipeline.run(str(img_path), str(page_out), save_artifacts=save_artifacts)
            page_results.append(_page_result(result, page_index))
            logger.info(
                "PDF 第 %d 页完成 rows=%d elapsed=%.2fs",
                page_index,
                len(result.export_rows),
                result.elapsed_sec,
            )

        elapsed = time.perf_counter() - t_all
        logger.info(
            "识别完成 type=pdf source=%s output=%s page_count=%d total_rows=%d elapsed=%.2fs",
            source_path,
            output_root,
            len(page_results),
            sum(len(p.rows) for p in page_results),
            elapsed,
        )
        if save_artifacts:
            for page in page_results:
                logger.info(
                    "识别产物 page=%d output_dir=%s artifact_keys=%s",
                    page.page_index,
                    page.output_dir,
                    list(page.artifact_paths.keys()),
                )
        return DocumentExtractResponse(
            source_path=str(source_path),
            source_type="pdf",
            page_count=len(page_results),
            elapsed_sec=elapsed,
            pages=page_results,
        )

    if not is_image_path(source_path):
        raise HTTPException(
            status_code=400,
            detail=f"不支持的文件类型: {source_path.suffix}（支持图片或 .pdf）",
        )

    result = pipeline.run(str(source_path), str(output_root), save_artifacts=save_artifacts)
    elapsed = time.perf_counter() - t_all
    logger.info(
        "识别完成 type=image source=%s output=%s rows=%d elapsed=%.2fs",
        source_path,
        output_root,
        len(result.export_rows),
        elapsed,
    )
    if save_artifacts and result.artifact_paths:
        logger.info("识别产物 output=%s keys=%s", output_root, list(result.artifact_paths.keys()))
    return DocumentExtractResponse(
        source_path=str(source_path),
        source_type="image",
        page_count=1,
        elapsed_sec=elapsed,
        pages=[_page_result(result, 1)],
    )


@app.on_event("startup")
def _startup() -> None:
    global _config_path
    env_cfg = os.environ.get("DIMENSION_CONFIG") or os.environ.get("PIPELINE_CONFIG")
    if env_cfg:
        _config_path = Path(env_cfg)
    else:
        from dimension_service.config.loader import _CENTRAL_CONFIG, _DEFAULT_CONFIG

        _config_path = _CENTRAL_CONFIG if _CENTRAL_CONFIG.is_file() else _DEFAULT_CONFIG
    configure_model_detect(_config_path)
    configure_dwg_drawing(_config_path)
    configure_prt_drawing(_config_path)
    cfg = load_config(_config_path)
    log_path = setup_logging_from_config(cfg, force=True)
    api_log_path = setup_model_api_logging(cfg, force=True)
    parse_log_paths = setup_drawing_parse_logging(cfg, force=True)
    try:
        warmup_runtime(cfg)
    except Exception:
        logger.exception("模型运行时预热失败（layout 池 / symbol）")
    q = (cfg.raw or {}).get("queue") or {}
    logger.info(
        "API 启动 config=%s log_file=%s model_api_log=%s drawing_parse_logs=%s queue.enabled=%s",
        _config_path,
        log_path,
        api_log_path,
        parse_log_paths,
        bool(q.get("enabled")),
    )


def _queue_cfg() -> dict:
    return (_get_config().raw or {}).get("queue") or {}


def _queue_redis_url() -> str:
    from dimension_service.workers.settings import dimension_redis_url

    return dimension_redis_url(_get_config())


def _queue_enabled() -> bool:
    q = _queue_cfg()
    return bool(q.get("enabled")) and bool(_queue_redis_url())


def _task_store():
    from dimension_service.jobs.store import TaskStore

    return TaskStore(Path(_get_config().base_dir) / "data" / "tasks")


class JobCreateRequest(BaseModel):
    """异步标注提取（共享磁盘路径；与 text-extract /v1/jobs 对齐）。"""

    image_path: str = Field(..., description="服务器可读的页图绝对路径")
    output_dir: str = Field(..., description="产物输出目录")
    job_id: str = ""
    job_label: str = ""
    save_artifacts: bool = True
    pages: Optional[List[int]] = None


class JobStatusResponse(BaseModel):
    task_id: str
    status: str
    error_message: str = ""
    result: Dict[str, Any] = Field(default_factory=dict)


@app.get("/health")
def health() -> Dict[str, str]:
    return {
        "status": "ok",
        "service": "dimension-service",
        "queue": str(_queue_enabled()),
    }


@app.post("/v1/jobs", response_model=JobStatusResponse, dependencies=[Depends(require_license)])
async def create_job(body: JobCreateRequest, response: Response) -> JobStatusResponse:
    """创建标注提取任务：queue.enabled 时入队 202；否则同步执行。"""
    image_path = Path(body.image_path).expanduser()
    if not image_path.is_file():
        raise HTTPException(status_code=400, detail=f"图像不存在: {body.image_path}")

    task_id = (body.job_id or "").strip() or uuid.uuid4().hex
    out_dir = Path(body.output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    if not _queue_enabled():
        logger.info("队列未启用，同步执行 task=%s", task_id)
        try:
            doc = await asyncio.to_thread(
                _run_document,
                image_path,
                out_dir,
                save_artifacts=body.save_artifacts,
                pages=body.pages,
                filename=body.job_label or image_path.name,
            )
            return JobStatusResponse(
                task_id=task_id,
                status="done",
                result=doc.model_dump(),
            )
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e)) from e

    from dimension_service.jobs.arq_client import enqueue_dimension_extract
    from dimension_service.jobs.store import DimensionTask

    store = _task_store()
    task = DimensionTask(
        task_id=task_id,
        status="pending",
        image_path=str(image_path.resolve()),
        output_dir=str(out_dir),
        job_label=body.job_label or image_path.name,
        save_artifacts=body.save_artifacts,
        pages=body.pages,
    )
    store.create(task)
    try:
        await enqueue_dimension_extract(_queue_redis_url(), task_id)
    except Exception as e:
        task.status = "failed"
        task.error_message = f"入队失败: {e}"
        store.save(task)
        raise HTTPException(status_code=503, detail=task.error_message) from e

    logger.info(
        "已入队 dimension 任务 task=%s filename=%s",
        task_id,
        task.job_label or image_path.name,
    )
    response.status_code = 202
    return JobStatusResponse(task_id=task_id, status="pending")


@app.get("/v1/jobs/{task_id}", response_model=JobStatusResponse)
def get_job(task_id: str) -> JobStatusResponse:
    task = _task_store().get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"任务不存在: {task_id}")
    return JobStatusResponse(
        task_id=task.task_id,
        status=task.status,
        error_message=task.error_message,
        result=dict(task.result or {}),
    )


@app.get("/v1/dimension/attribute-types", response_model=AttributeTypesResponse)
def list_attribute_types() -> AttributeTypesResponse:
    """返回尺寸类型列表（来自 dimension_types.yaml，不含未分类兜底项）。"""
    cfg = _get_config()
    config_dir = (
        getattr(cfg, "dimension_classify_config_dir", None)
        or cfg.dimension_classify_pool_path
        or None
    )
    try:
        data = get_attribute_types_list(config_dir)
    except FileNotFoundError as e:
        logger.error("尺寸类型配置不存在 path=%s", config_dir, exc_info=True)
        raise HTTPException(status_code=500, detail=f"尺寸类型配置不存在: {e}") from e
    except (yaml.YAMLError, OSError, KeyError, TypeError) as e:
        logger.exception("读取尺寸类型配置失败 path=%s", config_dir)
        raise HTTPException(status_code=500, detail=f"尺寸类型配置无效: {e}") from e
    return AttributeTypesResponse(
        version=data["version"],
        count=data["count"],
        items=[AttributeTypeItem(**item) for item in data["items"]],
    )


@app.post("/v1/dimension/extract", response_model=DocumentExtractResponse, dependencies=[Depends(require_license)])
def extract_by_path(req: ExtractPathRequest) -> DocumentExtractResponse:
    """按服务器本地文件路径执行尺寸识别（支持 PNG/JPG 或 PDF）。"""
    input_path = Path(req.input_path).expanduser()
    if not input_path.is_file():
        raise HTTPException(status_code=400, detail=f"文件不存在: {input_path}")

    if req.output_dir:
        out_root = Path(req.output_dir)
    elif is_pdf_path(input_path):
        out_root = input_path.parent / "output" / input_path.stem
    else:
        out_root = input_path.parent / "output" / input_path.stem

    logger.info(
        "请求 /v1/dimension/extract path=%s out_dir=%s pages=%s",
        input_path,
        out_root,
        req.pages,
    )
    try:
        return _run_document(
            input_path,
            out_root,
            save_artifacts=req.save_artifacts,
            pages=req.pages,
            filename=input_path.name,
        )
    except ValueError as e:
        logger.warning("识别失败 path=%s error=%s", input_path, e)
        raise HTTPException(status_code=400, detail=str(e)) from e
    except FileNotFoundError as e:
        logger.warning("识别失败 path=%s error=%s", input_path, e)
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.post("/v1/dimension/extract/upload", response_model=DocumentExtractResponse, dependencies=[Depends(require_license)])
async def extract_by_upload(
    file: UploadFile = File(...),
    save_artifacts: bool = Form(True),
    pages: Optional[str] = Form(
        None,
        description="PDF 页码，逗号分隔，如 1,2,3；仅 PDF 有效，省略则全部页",
    ),
) -> DocumentExtractResponse:
    """上传图片或 PDF 并执行尺寸识别（PDF 会先转为 PNG 再识别）。"""
    filename = file.filename or "upload"
    content = await file.read()
    suffix = guess_upload_suffix(filename, content)
    if suffix != ".pdf" and not is_image_path(f"dummy{suffix}"):
        raise HTTPException(
            status_code=400,
            detail=f"不支持的文件类型: {suffix}（支持 .pdf 或常见图片格式）",
        )

    work_root, work_id = _make_upload_work_root()
    input_path = work_root / f"input{suffix}"
    input_path.write_bytes(content)
    output_root = work_root / "output"

    page_list = _parse_pages_form(pages) if is_pdf_path(input_path) else None
    logger.info(
        "请求 /v1/dimension/extract/upload uuid=%s filename=%s input_path=%s "
        "output_root=%s size=%d bytes suffix=%s pages=%s save_artifacts=%s",
        work_id,
        filename,
        input_path,
        output_root,
        len(content),
        suffix,
        page_list,
        save_artifacts,
    )

    try:
        response = await asyncio.to_thread(
            _run_document,
            input_path,
            output_root,
            save_artifacts=save_artifacts,
            pages=page_list,
            filename=filename,
        )
        total_rows = sum(len(p.rows) for p in response.pages)
        logger.info(
            "上传识别完成 uuid=%s work_root=%s output_root=%s type=%s "
            "page_count=%d total_rows=%d elapsed=%.2fs",
            work_id,
            work_root,
            output_root,
            response.source_type,
            response.page_count,
            total_rows,
            response.elapsed_sec,
        )
        if save_artifacts:
            for page in response.pages:
                logger.info(
                    "上传产物 uuid=%s page=%d page_output=%s artifact_keys=%s",
                    work_id,
                    page.page_index,
                    page.output_dir,
                    list(page.artifact_paths.keys()),
                )
        return response
    except ValueError as e:
        logger.warning(
            "上传识别失败 uuid=%s work_root=%s filename=%s error=%s",
            work_id,
            work_root,
            filename,
            e,
        )
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.exception(
            "上传识别异常 uuid=%s work_root=%s filename=%s",
            work_id,
            work_root,
            filename,
        )
        raise HTTPException(status_code=500, detail=str(e)) from e
