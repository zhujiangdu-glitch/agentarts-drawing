"""智能识图服务。

本地没有安装 agentarts-sdk 时，用同一套协议提供：
GET /ping、POST /invocations、POST /invocations/files、POST /invocations/recognize，
并继续挂识图页。
安装 SDK 后，app 改为 AgentArtsRuntimeApp。上传和识图注册为自定义路径，
网关在前缀匹配下分别转发到 /files 与 /recognize。
发布命令在仓库根目录执行：agentarts configure --entrypoint drawing_recognize.app:app
"""

from __future__ import annotations

import asyncio
import os
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import FastAPI, File, Request, UploadFile
from fastapi.staticfiles import StaticFiles

from drawing_recognize import RECOGNIZE_BUILD, _log
from drawing_recognize.activity import inflight, track
from drawing_recognize.agent import get_agent
from drawing_recognize.otel_agentops import invocation_baggage
from drawing_recognize.paths import WEB_DIR, data_dir, to_data_relative
from drawing_recognize.routes.dimension import router as dimension_router
from drawing_recognize.routes.recognize import router as recognize_router
from drawing_recognize.routes.text import router as text_router
from drawing_recognize.uploads import resolve_upload, save_upload, save_upload_base64


def handle_invocation(payload: Optional[Dict[str, Any]], context: Any = None) -> Dict[str, Any]:
    """AgentArts 入站处理。平台示例使用 message，协议文档也允许 prompt。"""
    body = payload or {}
    message = str(body.get("message") or body.get("prompt") or "")
    file_path = str(body.get("file_path") or body.get("image_path") or "")
    try:
        page = int(body.get("page") or 1)
    except (TypeError, ValueError):
        page = 1
    session_id = getattr(context, "session_id", None) or body.get("session_id")
    user_id = getattr(context, "user_id", None) or body.get("user_id")
    try:
        with track(), invocation_baggage(session_id=session_id, user_id=user_id):
            result = get_agent().run(message, file_path=file_path, page=page)
    except Exception as exc:
        result = {"response": str(exc), "status": "error", "drawing": {}, "text": {}}
    if session_id:
        result["session_id"] = session_id
    return result


def handle_upload(payload: Optional[Dict[str, Any]], context: Any = None) -> Dict[str, Any]:
    """上传图纸。请求体为 filename 与 file_base64，成功时只返回 file_id。"""
    del context
    return save_upload_base64(payload)


def handle_recognize(payload: Optional[Dict[str, Any]], context: Any = None) -> Dict[str, Any]:
    """按 file_id 在容器数据目录中找到图纸，再返回识图 JSON。"""
    _log(f"BUILD={RECOGNIZE_BUILD} 进入 recognize")
    try:
        body = payload or {}
        file_id = str(body.get("file_id") or "").strip()
        if not file_id:
            return {"response": "缺少 file_id", "status": "error", "drawing": {}, "text": {}}
        try:
            file_path = resolve_upload(file_id)
        except ValueError as exc:
            return {"response": str(exc), "status": "error", "drawing": {}, "text": {}}
        result = handle_invocation(
            {
                "message": body.get("message") or body.get("prompt") or "",
                "file_path": file_path,
                "page": body.get("page") or 1,
                "session_id": body.get("session_id"),
            },
            context,
        )
        result["file_id"] = file_id
        return result
    except Exception as exc:
        import traceback

        _log(
            f"BUILD={RECOGNIZE_BUILD} type={type(exc).__name__} error={exc}\n{traceback.format_exc()}"
        )
        raise


async def _read_upload(request: Request) -> Dict[str, Any]:
    """本地接口同时接受 JSON 和 multipart。平台自定义路径只走 JSON。"""
    content_type = request.headers.get("content-type", "")
    if "multipart/form-data" in content_type:
        form = await request.form()
        upload = form.get("file")
        if upload is None or not hasattr(upload, "read"):
            return {"status": "error", "response": "缺少文件字段 file"}
        content = await upload.read()
        filename = getattr(upload, "filename", None) or "upload.bin"
        return save_upload(content, str(filename))
    return handle_upload(await request.json())


def _mount_business(app: FastAPI) -> None:
    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "service": "drawing_recognize"}

    @app.get("/ping")
    def ping() -> dict:
        return {"status": "HealthyBusy" if inflight.busy else "Healthy"}

    @app.post("/invocations")
    async def invocations(payload: Dict[str, Any]) -> Dict[str, Any]:
        return await asyncio.to_thread(handle_invocation, payload)

    async def recognize_files(payload: Dict[str, Any]) -> Dict[str, Any]:
        return await asyncio.to_thread(handle_recognize, payload)

    app.add_api_route("/invocations/files", _read_upload, methods=["POST"])
    app.add_api_route("/files", _read_upload, methods=["POST"])
    app.add_api_route("/invocations/recognize", recognize_files, methods=["POST"])
    app.add_api_route("/recognize", recognize_files, methods=["POST"])

    @app.post("/api/drawing-upload")
    async def archive_upload(file: UploadFile = File(...)) -> dict:
        content = await file.read()
        folder = data_dir() / "archive"
        folder.mkdir(parents=True, exist_ok=True)
        name = Path(file.filename or "upload").name
        dest = folder / f"{uuid.uuid4().hex}_{name}"
        dest.write_bytes(content)
        return {"path": to_data_relative(dest)}

    app.include_router(dimension_router)
    app.include_router(text_router)
    app.include_router(recognize_router)
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")


def _try_platform_app() -> Any:
    """装有 agentarts-sdk 时返回平台运行时应用，否则返回 None。"""
    if os.getenv("DRAWING_RECOGNIZE_LOCAL", "").strip() in {"1", "true", "TRUE"}:
        return None
    try:
        from agentarts.sdk import AgentArtsRuntimeApp
    except ImportError:
        return None
    app = AgentArtsRuntimeApp()

    @app.ping
    def platform_ping() -> str:
        """识别在线程中执行时，探活仍要立刻返回，并标明正在处理请求。"""
        return "HealthyBusy" if inflight.busy else "Healthy"

    @app.entrypoint
    def handler(payload: Dict[str, Any], context: Any = None) -> Dict[str, Any]:
        return handle_invocation(payload, context)

    # 平台运行时只内置 /ping、/invocations、/ws。识图页、上传和识别挂到同一进程，路径不变。
    business = FastAPI(title="智能识图", version="0.1.0")
    _mount_business(business)
    app.mount("/", business)
    return app


def create_app() -> Any:
    platform = _try_platform_app()
    if platform is not None:
        return platform
    app = FastAPI(title="智能识图", version="0.1.0")
    _mount_business(app)
    return app


app = create_app()
