"""绘图区上传接口。路径与现有识图页一致。"""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel

from drawing_recognize.activity import track
from drawing_recognize.agent import tool_payload
from drawing_recognize.paths import data_dir, resolve_under_data, to_data_relative
from drawing_recognize.schemas.page_result import parse_pages_spec
from drawing_recognize.tools.dimension_extract import extract_drawing_dimensions

router = APIRouter(prefix="/api/dimension", tags=["dimension"])

_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp", ".pdf"}


def _merge_dimension_parts(parts: list) -> dict:
    """多页时把每一页的 Tool 结果合成识图页原来的文档响应。"""
    pages = []
    elapsed = 0.0
    source_type = ""
    source_path = ""
    for part in parts:
        source_type = str(part.get("source_type") or source_type)
        source_path = str(part.get("source_path") or source_path)
        try:
            elapsed += float(part.get("elapsed_sec") or 0)
        except (TypeError, ValueError):
            pass
        pages.extend(part.get("pages") or [])
    return {
        "source_path": source_path,
        "source_type": source_type or "image",
        "page_count": len(pages) or len(parts),
        "elapsed_sec": elapsed,
        "pages": pages,
    }


def _guess_suffix(filename: str, content: bytes) -> str:
    if content[:5].startswith(b"%PDF-"):
        return ".pdf"
    suffix = Path(filename or "").suffix.lower()
    if suffix in _IMAGE_SUFFIXES:
        return suffix
    return suffix or ".bin"


class DimensionPathRequest(BaseModel):
    file_path: str
    save_artifacts: bool = True
    pages: Optional[str] = None


def _extract_saved(source: Path, pages: Optional[str], save_artifacts: bool) -> dict:
    try:
        page_list = parse_pages_spec(pages)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    targets = page_list or [1]
    relative = to_data_relative(source)

    def _run() -> dict:
        with track():
            parts = [
                tool_payload(
                    extract_drawing_dimensions.invoke(
                        {"file_path": relative, "page": page, "save_artifacts": save_artifacts}
                    )
                )
                for page in targets
            ]
        return _merge_dimension_parts(parts)

    try:
        return _run()
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/v1/dimension/extract")
async def extract_by_path(body: DimensionPathRequest) -> dict:
    """按数据目录内的相对路径识别绘图区，不再重复上传文件。"""
    try:
        source = resolve_under_data(body.file_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return await asyncio.to_thread(_extract_saved, source, body.pages, body.save_artifacts)


@router.post("/v1/dimension/extract/upload")
async def extract_by_upload(
    file: UploadFile = File(...),
    save_artifacts: bool = Form(True),
    pages: Optional[str] = Form(None),
) -> dict:
    """上传图片或 PDF，返回绘图区 ``pages[].rows``。"""
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="上传文件为空")
    suffix = _guess_suffix(file.filename or "upload", content)
    if suffix not in _IMAGE_SUFFIXES:
        raise HTTPException(status_code=400, detail=f"不支持的文件类型: {suffix}")
    work = data_dir() / "uploads" / uuid.uuid4().hex
    work.mkdir(parents=True, exist_ok=True)
    source = work / f"input{suffix}"
    source.write_bytes(content)
    return await asyncio.to_thread(_extract_saved, source, pages, save_artifacts)
