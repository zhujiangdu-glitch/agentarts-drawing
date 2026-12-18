"""智能识图 REST API（/api/recognize/*）。"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

from drawing_review_service.config import load_config
from drawing_review_service.config.loader import ReviewServiceConfig
from drawing_review_service.jobs.manager import JobManager
from drawing_review_service.recognition.manager import RecognitionManager
from drawing_review_service.recognition.schemas import VALID_TRACKS

router = APIRouter(prefix="/api/recognize", tags=["recognize"])


def _cfg_dep() -> ReviewServiceConfig:
    return load_config()


class RecognizeFromPathRequest(BaseModel):
    staged_path: str
    tracks: Optional[List[str]] = None
    pages: str = "1"
    source_filename: str = ""


class RecognizePrtGroupRequest(BaseModel):
    batch_upload_id: str
    prt_group: Dict[str, Any]
    tracks: Optional[List[str]] = None
    pages: str = "1"


class RecognizeBatchItem(BaseModel):
    staged_path: str
    pages: Optional[str] = None
    source_filename: str = ""


class RecognizeBatchPrtItem(BaseModel):
    batch_upload_id: Optional[str] = None
    prt_group: Dict[str, Any]
    pages: Optional[str] = None


class RecognizeBatchRequest(BaseModel):
    """薄 batch：一次创建并调度多个识图子任务。

    三选一或组合：
    - items: 已暂存文件路径列表
    - prt_groups: PRT 分组列表
    - batch_upload_id (+ 可选 file_indices): 展开 inspect-batch 暂存
    """

    items: Optional[List[RecognizeBatchItem]] = None
    prt_groups: Optional[List[RecognizeBatchPrtItem]] = None
    batch_upload_id: str = ""
    file_indices: Optional[List[int]] = None
    tracks: Optional[List[str]] = None
    pages: str = "1"


def _mgr(cfg: ReviewServiceConfig) -> RecognitionManager:
    if not cfg.recognition_enabled:
        raise HTTPException(status_code=503, detail="识图 API 未启用（recognition.enabled）")
    return RecognitionManager(cfg)


def _job_response(job) -> Dict[str, Any]:
    d = job.to_dict()
    d["tracks"] = dict(job.tracks)
    return d


@router.get("/capabilities")
def capabilities(cfg: ReviewServiceConfig = Depends(_cfg_dep)) -> Dict[str, Any]:
    return {
        "enabled": cfg.recognition_enabled,
        "tracks": sorted(VALID_TRACKS),
        "media": ["pdf", "image", "dwg", "prt"],
        "cad_parse": cfg.cad_parse_service_enabled,
        "text_extract": cfg.text_extract_enabled,
        "dimension": cfg.dimension_service_enabled and not cfg.skip_dimension_parse,
        "batch": {
            "enabled": True,
            "max_jobs": int(getattr(cfg, "recognition_batch_max_jobs", 50) or 50),
            "endpoints": ["POST /api/recognize/jobs/batch", "GET /api/recognize/batches/{batch_id}"],
        },
    }


@router.post("/inspect-batch")
async def inspect_batch(
    cfg: ReviewServiceConfig = Depends(_cfg_dep),
    files: List[UploadFile] = File(...),
) -> Dict[str, Any]:
    _mgr(cfg)
    if not files:
        raise HTTPException(status_code=400, detail="至少上传一个文件")
    staging = JobManager(cfg)
    items = [(await f.read(), f.filename or "upload") for f in files]
    try:
        return staging.stage_upload_batch(items)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.put("/prt-groups")
async def save_prt_groups(
    cfg: ReviewServiceConfig = Depends(_cfg_dep),
    batch_upload_id: str = Form(...),
    prt_groups: str = Form(...),
    prt_excluded_file_indices: str = Form("[]"),
) -> Dict[str, Any]:
    _mgr(cfg)
    try:
        groups = json.loads(prt_groups or "[]")
        if not isinstance(groups, list):
            raise ValueError
    except ValueError as e:
        raise HTTPException(status_code=400, detail="prt_groups 须为 JSON 数组") from e
    excluded: List[int] = []
    try:
        raw_ex = json.loads(prt_excluded_file_indices or "[]")
        if isinstance(raw_ex, list):
            excluded = [int(x) for x in raw_ex if str(x).strip().lstrip("-").isdigit()]
    except ValueError:
        excluded = []
    try:
        return JobManager(cfg).save_prt_groups(batch_upload_id, groups, excluded_indices=excluded)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@router.post("/jobs")
def create_job(
    req: RecognizeFromPathRequest,
    cfg: ReviewServiceConfig = Depends(_cfg_dep),
) -> Dict[str, Any]:
    mgr = _mgr(cfg)
    job = mgr.create_from_staged_file(
        req.staged_path,
        tracks=req.tracks,
        pages_spec=req.pages or "1",
        source_filename=req.source_filename,
    )
    job = mgr.schedule(job)
    return _job_response(job)


@router.post("/jobs/prt-group")
def create_prt_group_job(
    req: RecognizePrtGroupRequest,
    cfg: ReviewServiceConfig = Depends(_cfg_dep),
) -> Dict[str, Any]:
    mgr = _mgr(cfg)
    job = mgr.create_from_prt_group(
        req.batch_upload_id,
        req.prt_group,
        tracks=req.tracks,
        pages_spec=req.pages or "1",
    )
    job = mgr.schedule(job)
    return _job_response(job)


@router.post("/jobs/upload")
async def create_from_upload(
    cfg: ReviewServiceConfig = Depends(_cfg_dep),
    file: UploadFile = File(...),
    tracks: str = Form('["text","annotation"]'),
    pages: str = Form("1"),
) -> Dict[str, Any]:
    mgr = _mgr(cfg)
    content = await file.read()
    staged = JobManager(cfg).stage_upload(content, file.filename or "upload")
    try:
        track_list = json.loads(tracks or "[]")
        if not isinstance(track_list, list):
            track_list = None
    except ValueError:
        track_list = None
    job = mgr.create_from_staged_file(
        staged["staged_path"],
        tracks=track_list,
        pages_spec=pages or "1",
        source_filename=staged.get("filename") or "",
    )
    job = mgr.schedule(job)
    return _job_response(job)


@router.post("/jobs/batch")
def create_batch_jobs(
    req: RecognizeBatchRequest,
    cfg: ReviewServiceConfig = Depends(_cfg_dep),
) -> Dict[str, Any]:
    """批量创建识图子任务并入队；返回 batch_id 供轮询聚合状态。"""
    mgr = _mgr(cfg)
    items = [it.model_dump() for it in (req.items or [])]
    prt_groups = [pg.model_dump() for pg in (req.prt_groups or [])]
    try:
        batch = mgr.create_batch(
            items=items or None,
            prt_groups=prt_groups or None,
            batch_upload_id=req.batch_upload_id or "",
            file_indices=req.file_indices,
            tracks=req.tracks,
            pages_spec=req.pages or "1",
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    return batch.to_dict()


@router.get("/batches/{batch_id}")
def get_batch_status(
    batch_id: str,
    cfg: ReviewServiceConfig = Depends(_cfg_dep),
) -> Dict[str, Any]:
    """聚合查询 batch 下各 recognition job 状态。须注册在 /{recognition_id} 之前。"""
    mgr = _mgr(cfg)
    batch = mgr.get_batch(batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="batch 不存在")
    data = batch.to_dict()
    # 进度摘要，方便外部并发调用端展示
    statuses = [str(it.get("status") or "") for it in batch.items]
    data["progress"] = {
        "total": len(statuses),
        "completed": sum(1 for s in statuses if s == "completed"),
        "failed": sum(1 for s in statuses if s in ("failed", "create_failed")),
        "running": sum(1 for s in statuses if s == "running"),
        "pending": sum(1 for s in statuses if s == "pending"),
    }
    return data


@router.get("/{recognition_id}")
def get_status(
    recognition_id: str,
    cfg: ReviewServiceConfig = Depends(_cfg_dep),
) -> Dict[str, Any]:
    mgr = _mgr(cfg)
    job = mgr.get(recognition_id)
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return _job_response(job)


@router.get("/{recognition_id}/result")
def get_result(
    recognition_id: str,
    track: Optional[str] = None,
    cfg: ReviewServiceConfig = Depends(_cfg_dep),
) -> Dict[str, Any]:
    mgr = _mgr(cfg)
    if track:
        if track not in VALID_TRACKS:
            raise HTTPException(status_code=400, detail="无效 track")
        try:
            return mgr.get_track_result(recognition_id, track)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="任务不存在") from None
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
    try:
        return mgr.build_combined_result(recognition_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="任务不存在") from None


@router.get("/{recognition_id}/viewer")
def get_viewer(
    recognition_id: str,
    request: Request,
    cfg: ReviewServiceConfig = Depends(_cfg_dep),
) -> Dict[str, Any]:
    mgr = _mgr(cfg)
    try:
        return mgr.build_viewer_payload(recognition_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="任务不存在") from None
