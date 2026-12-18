"""绘图区尺寸提取。调用 pipeline_all 的 HTTP 尺寸流水线，不在本进程加载权重。"""

from __future__ import annotations

import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from langchain_core.tools import tool

import drawing_recognize.config  # 写入尺寸 VLM 与算力服务地址
from drawing_recognize.paths import (
    data_dir,
    ensure_pipeline_all,
    relativize_data_paths,
    resolve_under_data,
)


def _load_run_document():
    """加载会请求远程版面、符号和尺寸 OCR 的流水线。"""
    ensure_pipeline_all()
    for name in list(sys.modules):
        if name == "dimension_service" or name.startswith("dimension_service."):
            loaded = sys.modules[name]
            origin = str(getattr(loaded, "__file__", "") or "")
            if "drawing_parse_service" in origin.replace("\\", "/"):
                del sys.modules[name]
    from dimension_service.api.app import _run_document

    return _run_document


def extract_dimensions_file(
    file_path: str,
    pages: Optional[List[int]] = None,
    *,
    save_artifacts: bool = True,
    work_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """对图片或 PDF 跑绘图区识别，返回与 ``/v1/dimension/extract/upload`` 相同的字典。"""
    run_document = _load_run_document()
    source = resolve_under_data(file_path)

    root = work_root if work_root is not None else data_dir() / "dimension" / uuid.uuid4().hex
    root.mkdir(parents=True, exist_ok=True)
    response = run_document(
        source,
        root / "output",
        save_artifacts=save_artifacts,
        pages=pages,
    )
    if hasattr(response, "model_dump"):
        payload = response.model_dump()
    else:
        payload = response.dict()
    return relativize_data_paths(payload)


def extract_dimensions_page(
    file_path: str,
    page: int = 1,
    *,
    save_artifacts: bool = True,
    work_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """单页入口。PDF 只跑 ``page``；图片忽略页码。"""
    source = resolve_under_data(file_path)
    pages = [int(page)] if source.suffix.lower() == ".pdf" else None
    return extract_dimensions_file(
        file_path,
        pages,
        save_artifacts=save_artifacts,
        work_root=work_root,
    )


@tool
def extract_drawing_dimensions(file_path: str, page: int = 1, save_artifacts: bool = True) -> Dict[str, Any]:
    """识别工程图绘图区尺寸，返回 pages[].rows 及 detection_box。"""
    return extract_dimensions_page(file_path, page=page, save_artifacts=save_artifacts)
