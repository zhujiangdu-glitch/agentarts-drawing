"""调用方上传的图纸落在运行时数据目录，再用 file_id 取回。"""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Optional
from uuid import uuid4

from drawing_recognize.paths import data_dir, resolve_under_data, to_data_relative

_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp", ".pdf"}
_FILE_ID = re.compile(r"[0-9a-f]{32}")


def save_upload(content: bytes, filename: str) -> dict:
    """写入数据目录并返回 file_id。失败时返回 status=error，不抛给调用方。"""
    if not content:
        return {"status": "error", "response": "上传文件为空"}
    name = Path(filename or "upload").name
    suffix = ".pdf" if content[:5].startswith(b"%PDF-") else Path(name).suffix.lower()
    if suffix not in _SUFFIXES:
        return {"status": "error", "response": f"不支持的文件类型: {suffix or '未知'}"}

    file_id = uuid4().hex
    folder = data_dir() / "uploads" / file_id
    folder.mkdir(parents=True, exist_ok=False)
    (folder / f"source{suffix}").write_bytes(content)
    (folder / "meta.json").write_text(
        json.dumps({"file_id": file_id, "filename": name}, ensure_ascii=False),
        encoding="utf-8",
    )
    return {"status": "success", "file_id": file_id, "filename": name}


def save_upload_base64(payload: Optional[dict]) -> dict:
    """从 JSON 正文中的 file_base64 落盘。AgentArts 网关把请求体原样交给处理函数。"""
    body = payload or {}
    encoded = str(body.get("file_base64") or body.get("content_base64") or "").strip()
    if not encoded:
        return {"status": "error", "response": "缺少 file_base64"}
    try:
        content = base64.b64decode(encoded, validate=False)
    except Exception:
        return {"status": "error", "response": "file_base64 无法解码"}
    filename = str(body.get("filename") or "upload.bin")
    return save_upload(content, filename)


def resolve_upload(file_id: str) -> str:
    """按 file_id 找到容器内文件，返回数据目录下的相对路径。"""
    token = str(file_id or "").strip().lower()
    if not _FILE_ID.fullmatch(token):
        raise ValueError("file_id 无效")
    folder = data_dir() / "uploads" / token
    matches = [
        path
        for path in folder.glob("source.*")
        if path.is_file() and path.suffix.lower() in _SUFFIXES
    ]
    if len(matches) != 1:
        raise ValueError(f"文件不存在: {token}")
    return to_data_relative(resolve_under_data(matches[0]))
