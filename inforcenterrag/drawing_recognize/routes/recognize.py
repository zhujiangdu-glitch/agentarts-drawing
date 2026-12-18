"""单页并行识别。页面仍走两个原接口；此入口给链本身使用。"""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile

from drawing_recognize.chains.recognize_page import run_recognize_page
from drawing_recognize.paths import data_dir

router = APIRouter(tags=["recognize"])

_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp", ".pdf"}


@router.post("/api/recognize/page")
async def recognize_page(
    file: UploadFile = File(...),
    page: int = Form(1),
    save_artifacts: bool = Form(True),
) -> dict:
    """同一页并行执行绘图区识别和文本四块。"""
    if page < 1:
        raise HTTPException(status_code=400, detail="页码必须从 1 开始")
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="上传文件为空")
    suffix = ".pdf" if content[:5].startswith(b"%PDF-") else Path(file.filename or "").suffix.lower()
    if suffix not in _IMAGE_SUFFIXES:
        raise HTTPException(status_code=400, detail=f"不支持的文件类型: {suffix or '未知'}")

    work = data_dir() / "recognize" / uuid.uuid4().hex
    work.mkdir(parents=True, exist_ok=True)
    source = work / f"input{suffix or '.bin'}"
    source.write_bytes(content)
    try:
        return await asyncio.to_thread(
            run_recognize_page,
            str(source),
            page,
            save_artifacts=save_artifacts,
            work_root=str(work),
        )
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
