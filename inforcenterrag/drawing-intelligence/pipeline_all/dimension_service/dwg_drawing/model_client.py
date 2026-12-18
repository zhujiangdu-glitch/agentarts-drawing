"""调用配置中的 layout / symbol 模型 HTTP API。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List


class ModelApiError(RuntimeError):
    pass


@dataclass(frozen=True)
class ModelDetectOutcome:
    """单次 layout / symbol 模型 API 调用结果。"""

    detections: List[dict]
    elapsed_sec: float = 0.0
    meta: Dict[str, Any] | None = None


def _parse_outcome(resp: dict) -> ModelDetectOutcome:
    meta = dict(resp.get("meta") or {})
    return ModelDetectOutcome(
        detections=list(resp.get("detections") or []),
        elapsed_sec=float(meta.get("elapsed_sec") or 0.0),
        meta=meta,
    )


def layout_detect(base_url: str, image_path: str, *, conf: float) -> ModelDetectOutcome:
    from pipeline_shared.ai_model_client import drawing_layout_detect

    try:
        return _parse_outcome(drawing_layout_detect(image_path, base_url=base_url or None, conf=conf))
    except Exception as exc:
        raise ModelApiError(str(exc)) from exc


def symbol_detect(
    base_url: str,
    image_path: str,
    *,
    conf: float,
    slice_enabled: bool,
) -> ModelDetectOutcome:
    from pipeline_shared.ai_model_client import drawing_symbol_detect

    try:
        return _parse_outcome(drawing_symbol_detect(image_path, base_url=base_url or None, conf=conf))
    except Exception as exc:
        raise ModelApiError(str(exc)) from exc


def detections_to_xyxy(detections: List[dict]) -> List[dict]:
    out: List[dict] = []
    for det in detections:
        bbox = det.get("bbox") or []
        if len(bbox) < 4:
            continue
        out.append(
            {
                "xyxy": [float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])],
                "confidence": float(det.get("confidence") or 0),
                "label": str(det.get("label") or ""),
            }
        )
    return out
