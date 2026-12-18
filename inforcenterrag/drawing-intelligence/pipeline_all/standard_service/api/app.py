"""[SERVICE-SHELL][SHARED-DATA][ASYNC-PIPELINE] standard-service FastAPI。

薄封装 StandardManager；核心逻辑在 standard_service.standards。
data_dir 与 gateway 共用 drawing_review_service/data/standards/；publish 写入 rules_dir。
上传后后台线程跑切片→抽取→映射；对外 /v1/standards/*；gateway 代理为 /api/standards/*。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from models_cache.bootstrap import apply_models_cache

apply_models_cache()

from drawing_review_service.logging.job_context import setup_job_logging_from_config
from drawing_review_service.rules.registry import RuleRegistry
from standard_service.standards.manager import SliceImageError, StandardManager
from standard_service.config import load_config

_cfg = load_config()
setup_job_logging_from_config(_cfg)
_manager = StandardManager(_cfg)
_registry = RuleRegistry(_cfg.rules_dir)

app = FastAPI(title="standard-service", version="0.1.0")


class StandardPublishRequest(BaseModel):
    draft_ids: List[str]
    package_id: Optional[str] = "all_rules"


class StandardResumeRequest(BaseModel):
    """断点续跑：slice=全量；extract=复用切片后抽取+映射。空则自动选。"""

    from_stage: Optional[str] = None


class StandardPublishStructuredRequest(BaseModel):
    """单条草稿以结构化规则入库。"""

    draft_id: str
    package_id: Optional[str] = "all_rules"
    review_area: str
    conditions: List[Dict[str, Any]]


class StandardDraftUpdateRequest(BaseModel):
    name: Optional[str] = None
    audit_prompt: Optional[str] = None
    rule_type: Optional[str] = None
    target_area_or_class: Optional[str] = None
    severity: Optional[str] = None
    text_audit_grain: Optional[str] = None
    property: Optional[str] = None
    drawing_formats: Optional[List[str]] = None
    modification_suggestion: Optional[str] = None


@app.get("/health")
def health() -> Dict[str, str]:
    return {"status": "ok", "service": "standard-service"}


@app.get("/v1/standards")
def list_standards() -> List[Dict[str, Any]]:
    return [_manager.summary_for_api(j) for j in _manager.list_standards()]


@app.get("/v1/standards/{standard_id}")
def get_standard(standard_id: str) -> Dict[str, Any]:
    job = _manager.get_standard(standard_id)
    if job is None:
        raise HTTPException(status_code=404, detail="标准不存在")
    data = job.to_dict()
    data["summary"] = _manager.summary_for_api(job)
    return data


@app.get("/v1/standards/{standard_id}/slices")
def get_standard_slices(standard_id: str) -> Dict[str, Any]:
    job = _manager.get_standard(standard_id)
    if job is None:
        raise HTTPException(status_code=404, detail="标准不存在")
    manifest = _manager.get_slices_manifest(standard_id)
    if manifest is None:
        return {
            "slices": [],
            "slice_count": 0,
            "status": job.status.value if hasattr(job.status, "value") else str(job.status),
            "ready": False,
            "message": "切片处理中，请稍候刷新",
        }
    manifest = dict(manifest)
    manifest["ready"] = True
    return manifest


def _media_type_for_image(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in {".jpg", ".jpeg"}:
        return "image/jpeg"
    if suffix == ".png":
        return "image/png"
    if suffix == ".webp":
        return "image/webp"
    return "application/octet-stream"


@app.get("/v1/standards/{standard_id}/slices/{slice_id}/image")
def get_standard_slice_image(standard_id: str, slice_id: str) -> FileResponse:
    """按业务 ID 下载切片主图二进制（分机调用方无需共盘/绝对路径）。"""
    try:
        path = _manager.get_slice_image_path(standard_id, slice_id)
    except SliceImageError as e:
        raise HTTPException(
            status_code=404,
            detail={
                "code": e.code,
                "message": e.message,
                "standard_id": standard_id,
                "slice_id": slice_id,
            },
        ) from e
    filename = path.name or f"{slice_id}.jpg"
    return FileResponse(
        path,
        media_type=_media_type_for_image(path),
        filename=filename,
        content_disposition_type="inline",
    )


@app.post("/v1/standards/upload")
async def upload_standard(
    file: UploadFile = File(...),
    name: str = Form(""),
) -> Dict[str, Any]:
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="请上传 PDF 文件")
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="文件为空")
    try:
        job = _manager.create_from_upload(file.filename, content, display_name=name.strip())
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return _manager.summary_for_api(job)


@app.put("/v1/standards/{standard_id}/drafts/{draft_id}")
def update_standard_draft(
    standard_id: str,
    draft_id: str,
    req: StandardDraftUpdateRequest,
) -> Dict[str, Any]:
    try:
        draft = _manager.update_draft(
            standard_id,
            draft_id,
            **req.model_dump(exclude_none=True),
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    return draft.to_dict()


@app.delete("/v1/standards/{standard_id}/drafts/{draft_id}")
def delete_standard_draft(standard_id: str, draft_id: str) -> Dict[str, bool]:
    try:
        _manager.delete_draft(standard_id, draft_id)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    return {"deleted": True}


@app.post("/v1/standards/{standard_id}/publish")
def publish_standard_drafts(standard_id: str, req: StandardPublishRequest) -> Dict[str, Any]:
    if not req.draft_ids:
        raise HTTPException(status_code=400, detail="draft_ids 不能为空")
    try:
        return _manager.publish(
            standard_id,
            req.draft_ids,
            _registry,
            package_id=(req.package_id or "all_rules").strip() or "all_rules",
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@app.post("/v1/standards/{standard_id}/publish-structured")
def publish_standard_draft_structured(
    standard_id: str, req: StandardPublishStructuredRequest
) -> Dict[str, Any]:
    if not req.draft_id.strip():
        raise HTTPException(status_code=400, detail="draft_id 不能为空")
    if not req.conditions:
        raise HTTPException(status_code=400, detail="conditions 不能为空")
    try:
        return _manager.publish_structured(
            standard_id,
            req.draft_id.strip(),
            _registry,
            package_id=(req.package_id or "all_rules").strip() or "all_rules",
            review_area=req.review_area,
            conditions=list(req.conditions),
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@app.post("/v1/standards/{standard_id}/resume")
def resume_standard(standard_id: str, req: StandardResumeRequest) -> Dict[str, Any]:
    try:
        job = _manager.resume(standard_id, from_stage=req.from_stage)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return _manager.summary_for_api(job)


@app.delete("/v1/standards/{standard_id}")
def delete_standard(standard_id: str) -> Dict[str, bool]:
    if not _manager.delete_standard(standard_id):
        raise HTTPException(status_code=404, detail="标准不存在")
    return {"deleted": True}
