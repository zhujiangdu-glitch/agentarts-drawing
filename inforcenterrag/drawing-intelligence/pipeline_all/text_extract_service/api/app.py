"""[SERVICE-SHELL] text-extract-service FastAPI。

核心 pipeline 在 text_extract_service.pipeline；仍依赖 drawing_review_service 的
schemas/parse 辅助（Phase 6+ d 待解耦）。对外 /v1/extract/*；gateway 代理不变。

上传接口 ``POST /v1/extract/upload`` 对齐 dimension 的 multipart 体验：文件落盘到
服务 ``data_dir/uploads/<uuid>/``，无需调用方事先具备共享盘路径。
"""

from __future__ import annotations

import asyncio
import importlib
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from models_cache.bootstrap import apply_models_cache

apply_models_cache()

from drawing_review_service.logging.job_context import job_logger, setup_job_logging
from text_extract_service.api.upload_utils import parse_pages_form, resolve_upload_image
from text_extract_service.config import load_config
from text_extract_service.jobs.arq_client import enqueue_table_extract, enqueue_text_extract
from text_extract_service.jobs.store import ExtractTask, TaskStore
from text_extract_service.pipeline.runner import (
    run_table_extract_with_tags,
    run_table_tag_only,
    run_text_extract,
)
from pipeline_shared.license_guard import register_license_exception_handler, require_license

stdlib_logging = importlib.import_module("logging")
logger = stdlib_logging.getLogger(__name__)

_cfg = load_config()
_store = TaskStore(_cfg.data_dir / "tasks")
setup_job_logging(
    level=_cfg.log_level,
    log_file=_cfg.log_file,
    console=_cfg.log_console,
    retention_days=_cfg.log_rotation_retention_days,
    max_bytes=_cfg.log_rotation_max_bytes,
    backup_count=_cfg.log_rotation_backup_count,
    datefmt=_cfg.log_datefmt,
)

app = FastAPI(title="text-extract-service", version="0.1.0")
register_license_exception_handler(app)

from text_extract_service.api.dwg_text_routes import router as dwg_text_router  # noqa: E402
from text_extract_service.api.prt_text_routes import router as prt_text_router  # noqa: E402

app.include_router(dwg_text_router)
app.include_router(prt_text_router)


class ExtractRequest(BaseModel):
    image_path: str = Field(..., description="共享存储上的页图绝对路径")
    output_dir: str = Field(..., description="写入 text_coord 产物目录")
    job_id: str = ""
    job_label: str = ""
    dpi: Optional[int] = None


class ExtractResponse(BaseModel):
    task_id: str
    status: str
    error_message: str = ""
    parse_warnings: list[str] = Field(default_factory=list)
    text_areas: Dict[str, Any] = Field(default_factory=dict)
    artifacts: Dict[str, str] = Field(default_factory=dict)
    job_kind: str = "full"
    tags_by_crop: Dict[str, List[str]] = Field(default_factory=dict)
    merged: Dict[str, Any] = Field(default_factory=dict)
    pages: List[Dict[str, Any]] = Field(default_factory=list)
    wall_sec: Optional[float] = None
    text_coord_or_page: str = ""


def _task_to_response(task: ExtractTask) -> ExtractResponse:
    arts = dict(task.artifacts or {})
    return ExtractResponse(
        task_id=task.task_id,
        status=task.status,
        error_message=task.error_message,
        parse_warnings=list(task.parse_warnings),
        text_areas=dict(task.text_areas),
        artifacts=arts,
        job_kind=str(task.job_kind or "full"),
        tags_by_crop=dict(task.tags_by_crop or {}),
        merged=dict(task.merged or {}),
        pages=list(task.pages or []),
        wall_sec=task.wall_sec,
        text_coord_or_page=str(arts.get("text_coord_or_page") or task.text_coord_dir or ""),
    )


def _table_extract_payload(task: ExtractTask) -> Dict[str, Any]:
    """与 sync table-extract 返回形状对齐，供 Gateway/Eval 消费。"""
    resp = _task_to_response(task)
    return {
        "task_id": resp.task_id,
        "status": resp.status,
        "error_message": resp.error_message,
        "text_areas": resp.text_areas,
        "tags_by_crop": resp.tags_by_crop,
        "merged": resp.merged,
        "pages": resp.pages,
        "wall_sec": resp.wall_sec,
        "text_coord_or_page": resp.text_coord_or_page or task.text_coord_dir,
        "job_kind": "table_extract",
        "artifacts": resp.artifacts,
    }


def _make_upload_work_root() -> tuple[Path, str]:
    """创建上传工作目录：``data_dir/uploads/<uuid>/``。"""
    work_id = uuid.uuid4().hex
    work_root = (_cfg.data_dir / "uploads" / work_id).resolve()
    work_root.mkdir(parents=True, exist_ok=True)
    logger.info("上传任务目录已创建 uuid=%s work_root=%s", work_id, work_root)
    return work_root, work_id


def _run_inline(body: ExtractRequest, task_id: str) -> ExtractResponse:
    log = job_logger(
        __name__,
        job_id=task_id,
        job_label=body.job_label or Path(body.image_path).name,
        stage="parse",
        track="text",
    )
    log.info("同步执行提取 image=%s", body.image_path)
    result = run_text_extract(
        _cfg,
        body.image_path,
        Path(body.output_dir),
        job_id=task_id,
        job_label=body.job_label or Path(body.image_path).name,
        raster_dpi=body.dpi,
    )
    return ExtractResponse(
        task_id=task_id,
        status=result["status"],
        error_message=result.get("error_message") or "",
        parse_warnings=list(result.get("parse_warnings") or []),
        text_areas=result.get("text_areas") or {},
        artifacts=result.get("artifacts") or {},
    )


@app.get("/health")
def health() -> Dict[str, str]:
    return {"status": "ok", "service": "text-extract-service", "queue": str(_cfg.queue_enabled)}


@app.post("/v1/extract/sync", response_model=ExtractResponse, dependencies=[Depends(require_license)])
async def extract_sync(body: ExtractRequest) -> ExtractResponse:
    """同步提取（调试/queue.enabled=false 时使用）。"""
    image_path = Path(body.image_path).expanduser()
    if not image_path.is_file():
        raise HTTPException(status_code=400, detail=f"图像不存在: {body.image_path}")
    task_id = body.job_id or uuid.uuid4().hex
    try:
        return await asyncio.to_thread(_run_inline, body, task_id)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.post("/v1/extract/upload", response_model=ExtractResponse, dependencies=[Depends(require_license)])
async def extract_by_upload(
    file: UploadFile = File(..., description="页图或 PDF"),
    dpi: Optional[int] = Form(None, description="光栅化 DPI；默认用服务配置"),
    job_label: str = Form("", description="任务展示名"),
    pages: Optional[str] = Form(
        None,
        description="仅 PDF：页码（1-based），如 1 或 1,2；多页时仅处理第一页",
    ),
) -> ExtractResponse:
    """上传图片或 PDF 并同步做文本四块提取（对齐 dimension ``/extract/upload``）。

    文件写入 ``data_dir/uploads/<uuid>/``；PDF 先按页转 PNG。
    长任务仍建议 Gateway/共享盘走 ``POST /v1/jobs``；本接口便于脚本与联调直传文件。
    """
    filename = file.filename or "upload"
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="上传文件为空")

    work_root, work_id = _make_upload_work_root()
    output_dir = work_root / "output"
    output_dir.mkdir(parents=True, exist_ok=True)
    raster_dpi = dpi if dpi is not None else _cfg.raster_dpi
    page_list = parse_pages_form(pages)

    try:
        image_path, prep_warnings = resolve_upload_image(
            work_root,
            filename=filename,
            content=content,
            dpi=raster_dpi,
            pages=page_list,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.exception("上传落盘/转图失败 uuid=%s filename=%s", work_id, filename)
        raise HTTPException(status_code=400, detail=str(e)) from e

    label = (job_label or "").strip() or filename
    log = job_logger(
        __name__,
        job_id=work_id,
        job_label=label,
        stage="parse",
        track="text",
    )
    log.info(
        "请求 /v1/extract/upload uuid=%s filename=%s image=%s size=%d dpi=%s",
        work_id,
        filename,
        image_path,
        len(content),
        raster_dpi,
    )

    body = ExtractRequest(
        image_path=str(image_path),
        output_dir=str(output_dir),
        job_id=work_id,
        job_label=label,
        dpi=raster_dpi,
    )
    try:
        result = await asyncio.to_thread(_run_inline, body, work_id)
    except Exception as e:
        log.exception("上传提取异常 uuid=%s", work_id)
        raise HTTPException(status_code=500, detail=str(e)) from e

    if prep_warnings:
        result.parse_warnings = list(prep_warnings) + list(result.parse_warnings or [])
    # 便于调用方定位落盘位置
    artifacts = dict(result.artifacts or {})
    artifacts.setdefault("upload_work_root", str(work_root))
    artifacts.setdefault("upload_image_path", str(image_path))
    result.artifacts = artifacts
    log.info(
        "上传提取完成 uuid=%s status=%s work_root=%s",
        work_id,
        result.status,
        work_root,
    )
    return result


@app.post("/v1/jobs", dependencies=[Depends(require_license)])
async def create_job(body: ExtractRequest, response: Response) -> ExtractResponse:
    """创建提取任务：queue.enabled=true 时入队并 202；否则同步返回 200。"""
    image_path = Path(body.image_path).expanduser()
    if not image_path.is_file():
        raise HTTPException(status_code=400, detail=f"图像不存在: {body.image_path}")

    task_id = body.job_id or uuid.uuid4().hex
    log = job_logger(
        __name__,
        job_id=task_id,
        job_label=body.job_label or image_path.name,
        stage="parse",
        track="text",
    )

    if not _cfg.queue_enabled or not _cfg.redis_url:
        log.info("队列未启用，同步执行")
        try:
            return await asyncio.to_thread(_run_inline, body, task_id)
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e)) from e

    task = ExtractTask(
        task_id=task_id,
        status="pending",
        image_path=str(image_path.resolve()),
        output_dir=str(Path(body.output_dir).expanduser().resolve()),
        job_label=body.job_label or image_path.name,
        dpi=body.dpi,
    )
    _store.create(task)
    try:
        await enqueue_text_extract(_cfg.redis_url, task_id)
    except Exception as e:
        task.status = "failed"
        task.error_message = f"入队失败: {e}"
        _store.save(task)
        raise HTTPException(status_code=503, detail=task.error_message) from e

    log.info("已入队 text-extract 任务，Worker 将执行")
    response.status_code = 202
    return _task_to_response(task)


@app.get("/v1/jobs/{task_id}")
def get_job(task_id: str) -> Dict[str, Any]:
    task = _store.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"任务不存在: {task_id}")
    if str(task.job_kind or "full") == "table_extract":
        return _table_extract_payload(task)
    return _task_to_response(task).model_dump()


class TableTagRequest(BaseModel):
    """仅打标：复用已有 stage2_crops。"""

    text_coord_dir: str = Field(
        ...,
        description="page_dir（含 stage2_crops）或 text_coord 根目录绝对路径",
    )
    job_id: str = ""
    job_label: str = ""
    write_stage4: bool = Field(
        False,
        description="若 true，将 *_tags.json 写入 page_dir/stage4_vlm（默认不改原 parse）",
    )


class TableExtractRequest(BaseModel):
    text_coord_dir: str = Field(..., description="含 stage2_crops 的 page_dir 或 text_coord 根")
    tags_by_crop: Dict[str, List[str]] = Field(
        default_factory=dict,
        description="crop_id → tags；缺省时读 meta.tags；note 固定技术要求",
    )
    job_id: str = ""
    job_label: str = ""


@app.post("/v1/table-tag", dependencies=[Depends(require_license)])
async def table_tag_only(body: TableTagRequest) -> Dict[str, Any]:
    """同步：只跑 Stage4a table 打标，跳过 layout/OCR/字段抽取。"""
    root = Path(body.text_coord_dir).expanduser()
    if not root.exists():
        raise HTTPException(status_code=400, detail=f"目录不存在: {body.text_coord_dir}")
    task_id = body.job_id or uuid.uuid4().hex
    log = job_logger(
        __name__,
        job_id=task_id,
        job_label=body.job_label or "table-tag",
        stage="parse",
        track="text",
    )
    log.info("请求 /v1/table-tag dir=%s write_stage4=%s", root, body.write_stage4)

    def _run() -> Dict[str, Any]:
        return run_table_tag_only(
            _cfg,
            root,
            job_id=task_id,
            job_label=body.job_label or "table-tag",
            write_stage4=bool(body.write_stage4),
        )

    try:
        result = await asyncio.to_thread(_run)
    except FileNotFoundError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        log.exception("table-tag 失败")
        raise HTTPException(status_code=500, detail=str(e)) from e
    result["task_id"] = task_id
    return result


@app.post("/v1/table-extract", dependencies=[Depends(require_license)])
async def table_extract_with_tags(body: TableExtractRequest, response: Response) -> Dict[str, Any]:
    """旁路结构化：预设 tags → OCR + Stage4b。

    queue.enabled=true 时入 ARQ（多进程 Worker），返回 202，客户端轮询 GET /v1/jobs/{id}；
    否则仍在 API 进程内同步执行（200）。
    """
    root = Path(body.text_coord_dir).expanduser()
    if not root.exists():
        raise HTTPException(status_code=400, detail=f"目录不存在: {body.text_coord_dir}")
    # 空则新 uuid；调用方应保证不与 full extract 共用同一 job_id
    task_id = (body.job_id or "").strip() or uuid.uuid4().hex
    log = job_logger(
        __name__,
        job_id=task_id,
        job_label=body.job_label or "table-extract",
        stage="parse",
        track="text",
    )
    log.info(
        "请求 /v1/table-extract dir=%s tags_n=%s queue=%s",
        root,
        len(body.tags_by_crop or {}),
        bool(_cfg.queue_enabled and _cfg.redis_url),
    )

    tags = {
        str(k): [str(x) for x in (v or [])]
        for k, v in (body.tags_by_crop or {}).items()
    }

    if not _cfg.queue_enabled or not _cfg.redis_url:
        def _run() -> Dict[str, Any]:
            return run_table_extract_with_tags(
                _cfg,
                root,
                tags_by_crop=tags,
                job_id=task_id,
                job_label=body.job_label or "table-extract",
            )

        try:
            result = await asyncio.to_thread(_run)
        except FileNotFoundError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Exception as e:
            log.exception("table-extract 同步失败")
            raise HTTPException(status_code=500, detail=str(e)) from e
        result["task_id"] = task_id
        result["job_kind"] = "table_extract"
        return result

    task = ExtractTask(
        task_id=task_id,
        status="pending",
        job_kind="table_extract",
        image_path="",
        output_dir="",
        job_label=body.job_label or "table-extract",
        text_coord_dir=str(root.resolve()),
        tags_by_crop=tags,
    )
    _store.create(task)
    try:
        await enqueue_table_extract(_cfg.redis_url, task_id)
    except Exception as e:
        task.status = "failed"
        task.error_message = f"入队失败: {e}"
        _store.save(task)
        raise HTTPException(status_code=503, detail=task.error_message) from e

    log.info("已入队 table-extract，Worker 将执行")
    response.status_code = 202
    return _table_extract_payload(task)
