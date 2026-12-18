from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from creat_md.layout_utils import parse_layout_boxes

logger = logging.getLogger(__name__)

_PIPELINE_ALL = Path(__file__).resolve().parents[3]


def _ensure_pipeline_path() -> None:
    if str(_PIPELINE_ALL) not in sys.path:
        sys.path.insert(0, str(_PIPELINE_ALL))


def _boxes_from_remote(image_path: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    _ensure_pipeline_path()
    from pipeline_shared.ai_model_client import doc_layout_detect

    data = doc_layout_detect(image_path)
    dets = data.get("detections") or []
    boxes_raw: list[dict[str, Any]] = []
    for item in dets:
        if not isinstance(item, dict):
            continue
        bbox = item.get("bbox") or item.get("xyxy") or []
        if len(bbox) < 4:
            continue
        boxes_raw.append(
            {
                "label": str(item.get("label") or item.get("class_name") or "text"),
                "score": float(item.get("confidence") or item.get("score") or 0.0),
                "coordinate": [float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])],
                "cls_id": item.get("class_id"),
            }
        )
    payload = {"boxes": boxes_raw}
    img = cv2.imread(str(image_path))
    if img is None:
        raise FileNotFoundError(image_path)
    h, w = img.shape[:2]
    return parse_layout_boxes(payload, w, h, w, h), payload


def predict_layout_raw(image_path: Path, model_name: str) -> tuple[list[dict[str, Any]], Any]:
    """文档版面推理：HTTP 调 AI 模型服务 PP-DocLayout-L。"""
    del model_name
    return _boxes_from_remote(image_path)


def predict_layout_boxes(image_path: Path, model_name: str) -> list[dict[str, Any]]:
    boxes, _ = predict_layout_raw(image_path, model_name)
    return boxes
