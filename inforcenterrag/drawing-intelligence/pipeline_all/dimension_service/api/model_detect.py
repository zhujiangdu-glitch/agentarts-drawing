"""版面检测与特殊标注检测 HTTP API（纯推理，不落盘掩码/可视化）。

供 DWG/PRT 源图纸消费等下游通过 HTTP 调用；不影响 PDF 侧 ``DimensionExtractionPipeline``。
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from PIL import Image
from pydantic import BaseModel, Field, model_validator

from dimension_service.config import (
    build_symbol_detection_config,
    load_config,
)
from dimension_service.modules.symbol_detection import SymbolDetector
from dimension_service.utils.model_api_logging import log_model_api_call
from dimension_service.utils.pdf_convert import guess_upload_suffix, is_image_path

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1", tags=["model-detect"])

_detector_lock = threading.Lock()
_symbol_detectors: Dict[Tuple[float, bool], SymbolDetector] = {}

_config_path: Optional[Path] = None


class CoordinateMeta(BaseModel):
    unit: str = "pixel"
    origin: str = "top-left"
    format: str = "xyxy"


class DetectionItem(BaseModel):
    bbox: List[float] = Field(..., description="xyxy，像素坐标，原点左上")
    confidence: float
    label: str


class ModelDetectMeta(BaseModel):
    image_path: str
    image_width: int
    image_height: int
    coordinate: CoordinateMeta = Field(default_factory=CoordinateMeta)
    model_id: str
    model_version: str
    elapsed_sec: float
    params: Dict[str, Any] = Field(default_factory=dict)


class ModelDetectResponse(BaseModel):
    detections: List[DetectionItem]
    meta: ModelDetectMeta


class ImagePathRequest(BaseModel):
    """单张图像路径请求（layout / symbol 共用）。"""

    image_path: Optional[str] = Field(None, description="服务器可读的单张图像绝对路径")
    file_path: Optional[str] = Field(None, description="兼容字段，同 image_path")

    @model_validator(mode="after")
    def _require_path(self) -> ImagePathRequest:
        if not self.image_path and not self.file_path:
            raise ValueError("image_path 或 file_path 必填其一")
        return self

    @property
    def resolved_path(self) -> str:
        return (self.image_path or self.file_path or "").strip()


class LayoutDetectRequest(ImagePathRequest):
    conf: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0,
        description="推理置信度阈值；省略时使用 default.yaml layout_detection.conf",
    )


class SymbolDetectRequest(ImagePathRequest):
    conf: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0,
        description="推理置信度阈值；省略时使用 default.yaml symbol_detection_vlm.detection.conf",
    )
    slice_enabled: Optional[bool] = Field(
        None,
        description="是否启用滑动切分；省略时使用 default.yaml 中 slice.enabled",
    )


def configure_model_detect(config_path: Path) -> None:
    global _config_path
    _config_path = config_path.resolve()


def _get_cfg():
    if _config_path is None:
        return load_config()
    return load_config(_config_path)


def _resolve_model_meta(section: Dict[str, Any], *, default_model_id: str) -> tuple[str, str]:
    model_id = str(section.get("model_id") or default_model_id).strip() or default_model_id
    version = str(section.get("model_version") or "").strip()
    if not version:
        try:
            from pipeline_shared.model_registry import load_registry

            reg_path = _get_cfg().base_dir.parent / "model_weights" / "registry.yaml"
            if not reg_path.is_file():
                reg_path = Path(__file__).resolve().parents[2] / "model_weights" / "registry.yaml"
            registry = load_registry(str(reg_path))
            entry = (registry.get("models") or {}).get(model_id) or {}
            version = str(entry.get("active") or "").strip()
        except Exception:
            version = ""
    return model_id, version or "unknown"


def _default_layout_conf(cfg) -> float:
    ld = (cfg.raw or {}).get("layout_detection") or {}
    return float(ld.get("conf", getattr(cfg, "layout_conf", 0.5)))


def _default_symbol_conf_and_slice(cfg) -> tuple[float, bool]:
    det = ((cfg.raw or {}).get("symbol_detection_vlm") or {}).get("detection") or {}
    conf = float(det.get("conf", 0.25))
    slice_cfg = dict(det.get("slice") or {})
    return conf, bool(slice_cfg.get("enabled", False))


def _symbol_config_with_params(cfg, conf: float, slice_enabled: bool) -> Dict[str, Any]:
    symbol_cfg = build_symbol_detection_config(cfg)
    symbol_cfg["conf"] = conf
    slice_cfg = dict(symbol_cfg.get("slice") or {})
    slice_cfg["enabled"] = slice_enabled
    symbol_cfg["slice"] = slice_cfg
    symbol_cfg["visualization"] = {"save_bbox": False, "save_json": False}
    return symbol_cfg


class _LayoutHttpProxy:
    """转发到 AI 模型服务。"""

    def __init__(self, conf: float) -> None:
        self._conf = conf

    def detect(self, image_path: str) -> List[Dict[str, Any]]:
        from pipeline_shared.ai_model_client import (
            detections_from_response,
            drawing_layout_detect,
            load_ai_model_service_url,
        )

        cfg = _get_cfg()
        ld = (cfg.raw or {}).get("layout_detection") or {}
        # env / shared 优先，避免 docker yaml 误写 dimension:8068 导致 /v1/drawing/layout 404
        base = load_ai_model_service_url(cfg.raw) or str(ld.get("api_base_url") or "").rstrip("/")
        timeout_sec = int(ld.get("timeout_sec") or 180)
        data = drawing_layout_detect(
            image_path, base_url=base, conf=self._conf, timeout=timeout_sec
        )
        return detections_from_response(data)


def _get_layout_detector(conf: float):
    return _LayoutHttpProxy(conf)


def _get_symbol_detector(conf: float, slice_enabled: bool) -> SymbolDetector:
    cfg = _get_cfg()
    key = (conf, slice_enabled)
    with _detector_lock:
        detector = _symbol_detectors.get(key)
        if detector is None:
            detector = SymbolDetector(_symbol_config_with_params(cfg, conf, slice_enabled))
            _symbol_detectors[key] = detector
        return detector


def _read_image_size(image_path: Path) -> tuple[int, int]:
    with Image.open(image_path) as im:
        w, h = im.size
    return int(w), int(h)


def _validate_image_path(path_str: str) -> Path:
    path = Path(path_str).expanduser().resolve()
    if not path.is_file():
        raise HTTPException(status_code=400, detail=f"图像不存在: {path}")
    if not is_image_path(path):
        raise HTTPException(
            status_code=400,
            detail=f"不支持的文件类型: {path.suffix}（仅支持单张 PNG/JPG 等图像）",
        )
    return path


def _detections_to_items(detections: List[Dict[str, Any]]) -> List[DetectionItem]:
    items: List[DetectionItem] = []
    for det in detections:
        xyxy = det.get("xyxy") or det.get("bbox") or []
        if len(xyxy) < 4:
            continue
        items.append(
            DetectionItem(
                bbox=[float(xyxy[0]), float(xyxy[1]), float(xyxy[2]), float(xyxy[3])],
                confidence=float(det.get("confidence") or 0.0),
                label=str(det.get("class_name") or det.get("label") or ""),
            )
        )
    return items


def _run_layout_detect(image_path: Path, conf: float) -> ModelDetectResponse:
    cfg = _get_cfg()
    model_id, model_version = _resolve_model_meta(
        (cfg.raw or {}).get("layout_detection") or {},
        default_model_id="layout_rtdetr",
    )
    width, height = _read_image_size(image_path)
    t0 = time.perf_counter()
    try:
        raw = _get_layout_detector(conf).detect(str(image_path))
    except FileNotFoundError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        log_model_api_call(
            endpoint="layout_detect",
            image_basename=image_path.name,
            status="error",
            detection_count=0,
            elapsed_sec=time.perf_counter() - t0,
            model_id=model_id,
            params={"conf": conf},
            detail=str(e),
        )
        raise HTTPException(status_code=500, detail=f"版面检测失败: {e}") from e

    elapsed = time.perf_counter() - t0
    items = _detections_to_items(raw)
    log_model_api_call(
        endpoint="layout_detect",
        image_basename=image_path.name,
        status="ok",
        detection_count=len(items),
        elapsed_sec=elapsed,
        model_id=model_id,
        params={"conf": conf},
    )
    return ModelDetectResponse(
        detections=items,
        meta=ModelDetectMeta(
            image_path=str(image_path),
            image_width=width,
            image_height=height,
            model_id=model_id,
            model_version=model_version,
            elapsed_sec=elapsed,
            params={"conf": conf},
        ),
    )


def _run_symbol_detect(image_path: Path, conf: float, slice_enabled: bool) -> ModelDetectResponse:
    cfg = _get_cfg()
    det_section = ((cfg.raw or {}).get("symbol_detection_vlm") or {}).get("detection") or {}
    model_id, model_version = _resolve_model_meta(det_section, default_model_id="symbol_dfine")
    width, height = _read_image_size(image_path)
    t0 = time.perf_counter()
    try:
        raw = _get_symbol_detector(conf, slice_enabled).detect_on_image(str(image_path))
    except FileNotFoundError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        log_model_api_call(
            endpoint="symbol_detect",
            image_basename=image_path.name,
            status="error",
            detection_count=0,
            elapsed_sec=time.perf_counter() - t0,
            model_id=model_id,
            params={"conf": conf, "slice_enabled": slice_enabled},
            detail=str(e),
        )
        raise HTTPException(status_code=500, detail=f"特殊标注检测失败: {e}") from e

    elapsed = time.perf_counter() - t0
    items = _detections_to_items(raw)
    log_model_api_call(
        endpoint="symbol_detect",
        image_basename=image_path.name,
        status="ok",
        detection_count=len(items),
        elapsed_sec=elapsed,
        model_id=model_id,
        params={"conf": conf, "slice_enabled": slice_enabled},
    )
    return ModelDetectResponse(
        detections=items,
        meta=ModelDetectMeta(
            image_path=str(image_path),
            image_width=width,
            image_height=height,
            model_id=model_id,
            model_version=model_version,
            elapsed_sec=elapsed,
            params={"conf": conf, "slice_enabled": slice_enabled},
        ),
    )


def _parse_optional_bool_form(value: Optional[str]) -> Optional[bool]:
    if value is None or not str(value).strip():
        return None
    s = str(value).strip().lower()
    if s in {"1", "true", "yes", "on"}:
        return True
    if s in {"0", "false", "no", "off"}:
        return False
    raise HTTPException(status_code=400, detail=f"无法解析布尔值: {value}")


async def _save_upload_image(file: UploadFile) -> Path:
    filename = file.filename or "upload.png"
    content = await file.read()
    suffix = guess_upload_suffix(filename, content)
    if not is_image_path(f"dummy{suffix}"):
        raise HTTPException(
            status_code=400,
            detail=f"不支持的文件类型: {suffix}（仅支持单张 PNG/JPG 等图像）",
        )
    cfg = _get_cfg()
    work_id = uuid.uuid4().hex
    work_root = (Path(cfg.base_dir) / "output" / "model_api" / work_id).resolve()
    work_root.mkdir(parents=True, exist_ok=True)
    image_path = work_root / f"input{suffix}"
    image_path.write_bytes(content)
    logger.info("模型 API 上传已保存 uuid=%s path=%s size=%d", work_id, image_path, len(content))
    return image_path


@router.post("/layout/detect", response_model=ModelDetectResponse)
def layout_detect_by_path(req: LayoutDetectRequest) -> ModelDetectResponse:
    """版面区域检测（纯推理）。

    返回全部版面类别检测框，不做 ROI 涂白；调用方自行消费。
    """
    image_path = _validate_image_path(req.resolved_path)
    cfg = _get_cfg()
    conf = float(req.conf if req.conf is not None else _default_layout_conf(cfg))
    return _run_layout_detect(image_path, conf)


@router.post("/layout/detect/upload", response_model=ModelDetectResponse)
async def layout_detect_by_upload(
    file: UploadFile = File(...),
    conf: Optional[float] = Form(None),
) -> ModelDetectResponse:
    """上传单张图像执行版面检测。"""
    if conf is not None and not (0.0 <= conf <= 1.0):
        raise HTTPException(status_code=400, detail="conf 须在 0~1 之间")
    image_path = await _save_upload_image(file)
    cfg = _get_cfg()
    use_conf = float(conf if conf is not None else _default_layout_conf(cfg))
    return _run_layout_detect(image_path, use_conf)


@router.post("/symbol/detect", response_model=ModelDetectResponse)
def symbol_detect_by_path(req: SymbolDetectRequest) -> ModelDetectResponse:
    """特殊标注 YOLO 检测（纯推理）。

    输入为调用方准备好的单张工作图（可为原图或 layout 涂白后的 masked 图）；
    服务不执行 layout 涂白。
    """
    image_path = _validate_image_path(req.resolved_path)
    cfg = _get_cfg()
    default_conf, default_slice = _default_symbol_conf_and_slice(cfg)
    use_conf = float(req.conf if req.conf is not None else default_conf)
    slice_enabled = bool(req.slice_enabled if req.slice_enabled is not None else default_slice)
    return _run_symbol_detect(image_path, use_conf, slice_enabled)


@router.post("/symbol/detect/upload", response_model=ModelDetectResponse)
async def symbol_detect_by_upload(
    file: UploadFile = File(...),
    conf: Optional[float] = Form(None),
    slice_enabled: Optional[str] = Form(None),
) -> ModelDetectResponse:
    """上传单张图像执行特殊标注检测。"""
    if conf is not None and not (0.0 <= conf <= 1.0):
        raise HTTPException(status_code=400, detail="conf 须在 0~1 之间")
    image_path = await _save_upload_image(file)
    cfg = _get_cfg()
    default_conf, default_slice = _default_symbol_conf_and_slice(cfg)
    use_conf = float(conf if conf is not None else default_conf)
    parsed_slice = _parse_optional_bool_form(slice_enabled)
    use_slice = bool(parsed_slice if parsed_slice is not None else default_slice)
    return _run_symbol_detect(image_path, use_conf, use_slice)
