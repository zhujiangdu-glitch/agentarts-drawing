# -*- coding: utf-8 -*-
"""VLM 裁剪图方向校正：竖长切片顺时针旋转 90° 后再送多模态模型。"""

from __future__ import annotations

from typing import AbstractSet, Tuple

from PIL import Image

try:
    _ROTATE_CW_90 = Image.Transpose.ROTATE_270
except AttributeError:
    _ROTATE_CW_90 = Image.ROTATE_270  # type: ignore[attr-defined]


def resolve_crop_orient_enabled(
    class_name: str,
    *,
    global_enabled: bool,
    skip_classes: AbstractSet[str],
) -> bool:
    """全局开关开启且类别不在 skip_classes 时才允许旋转。"""
    if not global_enabled:
        return False
    cls = str(class_name or "").strip()
    if not cls:
        return global_enabled
    return cls not in skip_classes


def should_rotate_crop_for_vlm(
    width: int,
    height: int,
    *,
    enabled: bool,
    tall_ratio_threshold: float,
) -> bool:
    """标注文本一般宽>高；若 h > w * threshold 则视为竖排，需旋转。"""
    if not enabled or width <= 0 or height <= 0:
        return False
    threshold = float(tall_ratio_threshold)
    if threshold <= 0:
        return False
    return height > width * threshold


def orient_crop_for_vlm(
    img: Image.Image,
    *,
    enabled: bool,
    tall_ratio_threshold: float = 1.2,
) -> Tuple[Image.Image, bool]:
    """按先验对裁剪图做顺时针 90° 校正。

    Returns:
        (处理后的 RGB 图像, 是否已旋转)
    """
    base = img.convert("RGB")
    w, h = base.size
    if not should_rotate_crop_for_vlm(
        w, h, enabled=enabled, tall_ratio_threshold=tall_ratio_threshold
    ):
        return base, False
    return base.transpose(_ROTATE_CW_90), True
