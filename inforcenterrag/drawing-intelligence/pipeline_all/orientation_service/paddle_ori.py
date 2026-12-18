"""Paddle 文档方向分类封装。"""

from __future__ import annotations

import logging
import threading
from typing import Any, List, Optional, Tuple

from orientation_service.constants import K_TO_DEG, VALID_DEGS

logger = logging.getLogger(__name__)

_model_lock = threading.Lock()
_model: Any = None
_model_device: Optional[str] = None


def _as_list(val: Any) -> List[Any]:
    if val is None:
        return []
    if hasattr(val, "tolist"):
        val = val.tolist()
    if isinstance(val, (list, tuple)):
        return list(val)
    return [val]


def parse_paddle_result(res: Any) -> Tuple[Optional[int], Optional[float], Any]:
    """从 predict 单条结果取出角度与置信度。"""
    data: Any = res
    if hasattr(res, "json"):
        try:
            data = res.json
        except Exception:
            data = res
    if isinstance(data, dict) and "res" in data and isinstance(data["res"], dict):
        data = data["res"]
    if not isinstance(data, dict):
        try:
            data = dict(res)
        except Exception:
            return None, None, str(res)

    names = _as_list(data.get("label_names"))
    scores = _as_list(data.get("scores"))
    class_ids = _as_list(data.get("class_ids"))
    deg: Optional[int] = None
    if names:
        raw = str(names[0]).strip().replace("°", "")
        if raw.isdigit():
            deg = int(raw)
    if deg is None and class_ids:
        try:
            cid = int(class_ids[0])
            if cid in K_TO_DEG:
                deg = int(K_TO_DEG[cid])
        except (TypeError, ValueError):
            deg = None
    if deg not in VALID_DEGS:
        deg = None
    score = None
    if scores:
        try:
            score = float(scores[0])
        except (TypeError, ValueError):
            score = None
    return deg, score, data


def get_orientation_model(*, device: Optional[str] = None, model_name: str = "PP-LCNet_x1_0_doc_ori") -> Any:
    del device, model_name
    raise RuntimeError("方向分类已迁到 AI 模型服务，本进程不再加载 PP-LCNet")
