"""检测框通用工具（Ultralytics 结果转换）。

将 YOLO / RT-DETR 等 Ultralytics 推理结果统一为下游模块可消费的检测字典列表。
"""

from __future__ import annotations

from typing import Any, Dict, List

import numpy as np


def class_name(names: object, cid: int) -> str:
    """从 Ultralytics 模型 names 中解析类别 id 对应的类别名。

    Args:
        names: 模型 ``names`` 属性，通常为 dict 或序列。
        cid: 类别 id（整数）。

    Returns:
        类别名字符串；无法解析时回退为 id 的字符串形式。
    """
    nm = names.get(cid) if isinstance(names, dict) else None
    if nm is None and hasattr(names, "__getitem__"):
        try:
            nm = names[cid]
        except Exception:
            nm = str(cid)
    return str(nm) if nm is not None else str(cid)


def ultra_result_to_detections(r, names: object) -> List[Dict[str, Any]]:
    """将 Ultralytics 单张 predict 结果转为统一检测字典列表。

    Args:
        r: ``model.predict(...)[0]`` 返回的 Results 对象。
        names: 模型类别 id 到类别名的映射（``model.names``）。

    Returns:
        检测列表，每项含 class_id、class_name、confidence、xyxy
        （原图像素左上-右下坐标，float 列表）。无检测框时返回空列表。
    """
    if r.boxes is None or len(r.boxes) == 0:
        return []
    xyxy = r.boxes.xyxy.cpu().numpy()
    conf = r.boxes.conf.cpu().numpy()
    cls_ids = r.boxes.cls.cpu().numpy().astype(int)
    out: List[Dict[str, Any]] = []
    for j in range(len(r.boxes)):
        cid = int(cls_ids[j])
        out.append(
            {
                "class_id": cid,
                "class_name": class_name(names, cid),
                "confidence": float(conf[j]),
                "xyxy": [
                    float(xyxy[j, 0]),
                    float(xyxy[j, 1]),
                    float(xyxy[j, 2]),
                    float(xyxy[j, 3]),
                ],
            }
        )
    return out


def detections_from_arrays(
    boxes: np.ndarray,
    scores: np.ndarray,
    classes: np.ndarray,
    names: object,
) -> List[Dict[str, Any]]:
    """将合并后的 ndarray 检测转为统一字典列表（与 ultra_result_to_detections 同构）。"""
    out: List[Dict[str, Any]] = []
    for j in range(len(scores)):
        cid = int(classes[j])
        out.append(
            {
                "class_id": cid,
                "class_name": class_name(names, cid),
                "confidence": float(scores[j]),
                "xyxy": [
                    float(boxes[j, 0]),
                    float(boxes[j, 1]),
                    float(boxes[j, 2]),
                    float(boxes[j, 3]),
                ],
            }
        )
    return out
