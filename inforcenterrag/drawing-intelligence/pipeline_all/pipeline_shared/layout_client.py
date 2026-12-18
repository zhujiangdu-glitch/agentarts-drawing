"""调用配置中的版面检测 HTTP API。"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from pipeline_shared.ai_model_client import (
    AiModelClientError,
    detections_from_response,
    drawing_layout_detect,
)

logger = logging.getLogger(__name__)


class LayoutClientError(RuntimeError):
    pass


def api_response_to_detections(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """将 layout 响应转为内部检测字典列表。"""
    return detections_from_response(data)


def detect_layout(
    image_path: str,
    *,
    base_url: str,
    conf: Optional[float] = None,
    timeout_sec: int = 180,
) -> Dict[str, Any]:
    """按传入地址访问算力服务的版面检测接口。"""
    return detect_layout_upload(
        image_path, base_url=base_url, conf=conf, timeout_sec=timeout_sec
    )


def detect_layout_upload(
    image_path: str,
    *,
    base_url: str,
    conf: Optional[float] = None,
    timeout_sec: int = 180,
) -> Dict[str, Any]:
    """multipart 上传图像到 ``{base_url}/v1/drawing/layout/detect``。"""
    logger.info("layout 请求 url=%s/v1/drawing/layout/detect image=%s conf=%s", base_url.rstrip("/"), image_path, conf)
    try:
        return drawing_layout_detect(
            image_path, base_url=base_url or None, conf=conf, timeout=timeout_sec
        )
    except AiModelClientError as exc:
        raise LayoutClientError(str(exc)) from exc


def fetch_layout_detections(
    image_path: str,
    *,
    base_url: str,
    conf: Optional[float] = None,
    mode: str = "path",
    timeout_sec: int = 180,
) -> List[Dict[str, Any]]:
    """请求 layout API 并返回内部格式检测列表。"""
    _ = mode
    data = detect_layout_upload(
        image_path,
        base_url=base_url,
        conf=conf,
        timeout_sec=timeout_sec,
    )
    return api_response_to_detections(data)
