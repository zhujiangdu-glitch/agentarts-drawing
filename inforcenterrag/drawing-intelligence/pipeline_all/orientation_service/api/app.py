"""orientation-service FastAPI。"""

from __future__ import annotations

import logging
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, Literal, Optional, Union

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

_PKG_ROOT = Path(__file__).resolve().parents[2]
if str(_PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(_PKG_ROOT))

try:
    if str(_PKG_ROOT.parent) not in sys.path:
        sys.path.insert(0, str(_PKG_ROOT.parent))
    from models_cache.bootstrap import apply_models_cache

    apply_models_cache()
except Exception:
    pass

from dimension_service.utils.pdf_convert import guess_upload_suffix, is_image_path

from orientation_service.config.loader import OrientationServiceConfig, load_config
from orientation_service.correct import correct_orientation, write_orientation_artifact
from orientation_service.layout_client import LayoutClientError
from orientation_service.utils.logging_setup import ensure_logging_handlers, setup_logging_from_config
from orientation_service.utils.workdir import make_work_dir
from pipeline_shared.license_guard import register_license_exception_handler, require_license

logger = logging.getLogger(__name__)

_cfg: Optional[OrientationServiceConfig] = None


def get_cfg() -> OrientationServiceConfig:
    global _cfg
    if _cfg is None:
        _cfg = load_config()
    return _cfg


app = FastAPI(title="图纸方向校正服务", version="0.2.0")
register_license_exception_handler(app)


@app.on_event("startup")
def _startup() -> None:
    cfg = load_config()
    global _cfg
    _cfg = cfg
    log_path = setup_logging_from_config(cfg, force=True)
    logger.info(
        "orientation-service 启动 config=%s port=%d layout_mode=%s log_file=%s",
        cfg.config_path,
        cfg.port,
        cfg.layout_mode,
        log_path,
    )


class OrientationCorrectRequest(BaseModel):
    image_path: str = Field(..., description="服务器可读的单张图像绝对路径（共享盘 / 同机编排）")
    output_dir: Optional[str] = Field(
        None,
        description="可选；省略时写入服务 data/jobs/{work_id}/",
    )
    layout_conf: Optional[float] = Field(None, ge=0.0, le=1.0)


class OrientationVoteFields(BaseModel):
    detected_rotation_deg: int
    correction_rotation_deg: int
    correction_applied: bool
    detected_dir: str
    fallback: Optional[str] = None
    n_table_note: int = 0
    n_used: int = 0
    vote_counts: Dict[str, int] = Field(default_factory=dict)
    tie_break: bool = False
    slices: list = Field(default_factory=list)
    elapsed_sec: Optional[float] = None
    error: Optional[str] = None


class OrientationPathResponse(OrientationVoteFields):
    """同机 / 共享盘：返回服务端本地路径供下游直接读取。"""

    input_mode: Literal["path"] = "path"
    work_id: str = ""
    source_image_path: str
    upright_image_path: str
    orientation_json: str = ""


class OrientationUploadResponse(OrientationVoteFields):
    """远程 upload：仅返回角度 metadata 与 HTTP 下载 URL，不暴露服务端路径。"""

    input_mode: Literal["upload"] = "upload"
    work_id: str
    artifact_urls: Dict[str, str] = Field(default_factory=dict)


OrientationCorrectResponse = Union[OrientationPathResponse, OrientationUploadResponse]


def _artifact_urls(cfg: OrientationServiceConfig, work_id: str) -> Dict[str, str]:
    base = cfg.public_base_url.rstrip("/")
    prefix = f"{base}/v1/orientation/artifacts/{work_id}"
    return {
        "upright": f"{prefix}/upright",
        "orientation_json": f"{prefix}/orientation.json",
    }


def _work_root_for_id(work_id: str) -> Path:
    cfg = get_cfg()
    root = (cfg.base_dir / "jobs" / work_id).resolve()
    if not root.is_dir():
        raise HTTPException(status_code=404, detail=f"work_id 不存在: {work_id}")
    return root


def _vote_fields(result: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "detected_rotation_deg": int(result.get("detected_rotation_deg") or 0),
        "correction_rotation_deg": int(result.get("correction_rotation_deg") or 0),
        "correction_applied": bool(result.get("correction_applied")),
        "detected_dir": str(result.get("detected_dir") or "上"),
        "fallback": result.get("fallback"),
        "n_table_note": int(result.get("n_table_note") or 0),
        "n_used": int(result.get("n_used") or 0),
        "vote_counts": dict(result.get("vote_counts") or {}),
        "tie_break": bool(result.get("tie_break")),
        "slices": list(result.get("slices") or []),
        "elapsed_sec": result.get("elapsed_sec"),
        "error": result.get("error"),
    }


def _build_path_response(
    *,
    result: Dict[str, Any],
    orient_path: Path,
    work_id: str,
) -> OrientationPathResponse:
    upright = str(result.get("upright_image_path") or "")
    return OrientationPathResponse(
        work_id=work_id,
        input_mode="path",
        source_image_path=str(result.get("source_image_path") or ""),
        upright_image_path=upright,
        orientation_json=str(orient_path),
        **_vote_fields(result),
    )


def _build_upload_response(
    *,
    cfg: OrientationServiceConfig,
    result: Dict[str, Any],
    work_id: str,
) -> OrientationUploadResponse:
    return OrientationUploadResponse(
        work_id=work_id,
        input_mode="upload",
        artifact_urls=_artifact_urls(cfg, work_id),
        **_vote_fields(result),
    )


def _run_correct(
    image_path: str,
    output_dir: Path,
    *,
    cfg: OrientationServiceConfig,
    layout_conf: Optional[float],
    layout_mode: str,
    work_id: str,
    input_mode: Literal["path", "upload"],
) -> OrientationCorrectResponse:
    conf = float(layout_conf if layout_conf is not None else cfg.layout_conf)
    logger.info(
        "API 方向校正 work_id=%s input_mode=%s image=%s output_dir=%s layout_conf=%.2f",
        work_id,
        input_mode,
        image_path,
        output_dir,
        conf,
    )
    try:
        result = correct_orientation(
            image_path,
            output_dir,
            layout_base_url=cfg.layout_base_url,
            layout_conf=conf,
            layout_timeout_sec=cfg.layout_timeout_sec,
            vote_top_k=cfg.vote_top_k,
            vote_classes=list(cfg.vote_classes),
            layout_box_pad=cfg.layout_box_pad,
            paddle_device=cfg.paddle_device,
            paddle_model_name=cfg.paddle_model_name,
            paddle_inference=cfg.paddle_inference,
            upright_filename=cfg.upright_filename,
            layout_mode=layout_mode,
        )
    except LayoutClientError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e
    except FileNotFoundError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.exception("orientation correct failed work_id=%s", work_id)
        raise HTTPException(status_code=500, detail=str(e)) from e

    result["work_id"] = work_id
    orient_path = write_orientation_artifact(output_dir, result)
    ensure_logging_handlers()
    logger.info(
        "API 方向校正完成 work_id=%s detected=%d° applied=%s fallback=%s elapsed_sec=%s",
        work_id,
        int(result.get("detected_rotation_deg") or 0),
        bool(result.get("correction_applied")),
        result.get("fallback"),
        result.get("elapsed_sec"),
    )
    if input_mode == "upload":
        return _build_upload_response(cfg=cfg, result=result, work_id=work_id)
    return _build_path_response(result=result, orient_path=orient_path, work_id=work_id)


@app.get("/health")
def health() -> Dict[str, str]:
    return {"status": "ok"}


@app.post("/v1/orientation/correct", response_model=OrientationPathResponse, dependencies=[Depends(require_license)])
def orientation_correct(req: OrientationCorrectRequest) -> OrientationPathResponse:
    """共享盘 / 同机编排：JSON 传本地绝对路径。

    适用于 review-gateway 与 orientation 共享 ``data/jobs/`` 的场景。
    """
    cfg = get_cfg()
    image_path = str(Path(req.image_path).expanduser().resolve())
    if not Path(image_path).is_file():
        raise HTTPException(status_code=400, detail=f"图像不存在: {image_path}")

    if req.output_dir:
        output_dir = Path(req.output_dir).expanduser().resolve()
        work_id = output_dir.name if output_dir.name else uuid.uuid4().hex
    else:
        output_dir, work_id = make_work_dir(cfg.base_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    resp = _run_correct(
        image_path,
        output_dir,
        cfg=cfg,
        layout_conf=req.layout_conf,
        layout_mode=cfg.layout_mode,
        work_id=work_id,
        input_mode="path",
    )
    assert isinstance(resp, OrientationPathResponse)
    return resp


@app.post("/v1/orientation/correct/upload", response_model=OrientationUploadResponse, dependencies=[Depends(require_license)])
async def orientation_correct_upload(
    file: UploadFile = File(...),
    layout_conf: Optional[float] = Form(None),
) -> OrientationUploadResponse:
    """独立集成：multipart 上传图像，不依赖调用方与服务共享文件系统。

    返回 ``work_id``、方向 metadata 与 ``artifact_urls``；不返回服务端本地路径。
    """
    cfg = get_cfg()
    if layout_conf is not None and not (0.0 <= layout_conf <= 1.0):
        raise HTTPException(status_code=400, detail="layout_conf 须在 0~1 之间")

    content = await file.read()
    suffix = guess_upload_suffix(file.filename or "upload.png", content)
    if not is_image_path(f"dummy{suffix}"):
        raise HTTPException(status_code=400, detail=f"不支持的文件类型: {suffix}")

    output_dir, work_id = make_work_dir(cfg.base_dir)
    input_path = output_dir / f"input{suffix}"
    input_path.write_bytes(content)

    resp = _run_correct(
        str(input_path),
        output_dir,
        cfg=cfg,
        layout_conf=layout_conf,
        layout_mode="upload",
        work_id=work_id,
        input_mode="upload",
    )
    assert isinstance(resp, OrientationUploadResponse)
    return resp


@app.get("/v1/orientation/artifacts/{work_id}/upright")
def download_upright(work_id: str) -> FileResponse:
    """下载校正后的正向图。"""
    cfg = get_cfg()
    root = _work_root_for_id(work_id)
    path = root / cfg.upright_filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="校正图尚未生成")
    return FileResponse(path, media_type="image/png", filename=path.name)


@app.get("/v1/orientation/artifacts/{work_id}/orientation.json")
def download_orientation_json(work_id: str) -> FileResponse:
    """下载方向判定 metadata（JSON）。"""
    root = _work_root_for_id(work_id)
    path = root / "orientation.json"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="orientation.json 不存在")
    return FileResponse(path, media_type="application/json", filename="orientation.json")
