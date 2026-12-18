"""文本四块接口。路径与识图页现在调用的暂存、建任务、轮询、取结果一致。"""

from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel, Field

from drawing_recognize.jobs import stage_upload, text_jobs
from drawing_recognize.paths import resolve_under_data, to_data_relative
from drawing_recognize.schemas.page_result import parse_pages_spec

router = APIRouter(prefix="/api/text", tags=["text"])


class TextJobCreateRequest(BaseModel):
    image_path: str
    rule_ids: List[str] = Field(default_factory=list)
    pages: Optional[str] = None
    parse_tracks: Optional[List[str]] = None


@router.post("/api/upload/inspect-batch")
async def inspect_batch(files: List[UploadFile] = File(...)) -> dict:
    """暂存图纸。识图页只读取 ``files[0].staged_path``。"""
    if not files:
        raise HTTPException(status_code=400, detail="至少上传一个文件")
    first = files[0]
    content = await first.read()
    try:
        return stage_upload(first.filename or "upload", content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/jobs")
def create_job(body: TextJobCreateRequest) -> dict:
    """创建文本四块任务。``rule_ids`` 保留给页面入参，识图不跑审核规则。"""
    try:
        path = resolve_under_data(body.image_path)
        pages = parse_pages_spec(body.pages)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    page = pages[0] if pages else 1
    job = text_jobs.create(
        file_path=to_data_relative(path),
        page=page,
        source_filename=path.name,
    )
    return {
        "job_id": job["job_id"],
        "status": job["status"],
        "error_message": job["error_message"],
        "jobs": [job],
    }


@router.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict:
    job = text_jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return text_jobs.public_view(job)


@router.get("/api/jobs/{job_id}/parse")
def get_job_parse(job_id: str) -> dict:
    job = text_jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if job["status"] != "DONE":
        raise HTTPException(status_code=409, detail=f"任务尚未完成: {job['status']}")
    parse = job.get("parse") or {}
    parse = dict(parse)
    parse["job_id"] = job_id
    return parse
