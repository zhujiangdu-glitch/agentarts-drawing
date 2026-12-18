# -*- coding: utf-8 -*-
"""倒角标注模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar, Optional, Tuple

from .typing_compat import Self

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId
from .parse_utils import (
    RE_CHAMFER_C,
    RE_CHAMFER_WIDTH_ANGLE,
    is_vlm_tolerance,
    match_float,
    normalize_text,
    to_float,
    vlm_field,
)
from .registry import register_model


def _parse_width_angle(text: str) -> Tuple[Optional[float], Optional[float]]:
    """解析「(数量×)宽度×角度°」；空格已由正则忽略。"""
    m = RE_CHAMFER_WIDTH_ANGLE.search(normalize_text(text) or text or "")
    if not m:
        return None, None
    return to_float(m.group("width")), to_float(m.group("angle"))


@register_model
@dataclass
class ChamferModel(DimensionAnnotationBase):
    """
    倒角标注模型。

    对应属性池 ``chamfer``；规则参数 ``chamfer_width`` / ``chamfer_angle``。

    - C 型（国标）：``C1`` → 宽度 1、角度 45°；
    - 宽×角：``2x30°`` → 宽度 2、角度 30；
    - 数量×宽×角：``2x2x30°`` → 宽度 2、角度 30（数量不入库）。
    """

    attribute_id: ClassVar[AttributeId] = AttributeId.CHAMFER

    chamfer_width: Optional[float] = field(
        default=None,
        metadata={
            "description": (
                "倒角宽度（mm 或与图纸一致的单位）。"
                "OCR：C2 中的 2；或 2x30° / 2x2x30° 中乘号前的宽度。"
            )
        },
    )
    chamfer_angle: Optional[float] = field(
        default=None,
        metadata={
            "description": (
                "倒角角度（度）。"
                "OCR：2x30° / 0.5X45° 中 ° 前的数字；"
                "国标 C 型写法（如 C1）隐含 45°。"
            )
        },
    )

    def parse(self) -> Self:
        """
        解析倒角宽度与角度。

        策略
        ----
        1. 宽×角°（含可选数量前缀）→ 显式宽度与角度；
        2. C 型 / VLM C 前缀 → 宽度，角度按国标默认 45°。

        Returns
        -------
        ChamferModel
            自身；``chamfer_width`` / ``chamfer_angle`` 与 ``parse_ok`` 已更新。
        """
        self._reset_parse()
        text = self.text_for_parse()
        width, angle = _parse_width_angle(text)
        from_c_style = False
        if width is None:
            width = match_float(text, RE_CHAMFER_C)
            if width is not None:
                from_c_style = True
        if width is None:
            width = self._parse_width_from_vlm()
            if width is not None:
                from_c_style = True
        if width is not None:
            self.chamfer_width = width
        if angle is not None:
            self.chamfer_angle = angle
        elif from_c_style:
            # 国标：C1 表示宽度 1、倒角角度 45°
            self.chamfer_angle = 45.0
        return self._finalize_parse()

    def _parse_width_from_vlm(self) -> Optional[float]:
        """从尺寸公差 VLM 结果中读取 C 前缀的 base_value 作为宽度。"""
        if not is_vlm_tolerance(self.raw_json):
            return None
        prefix = (vlm_field(self.raw_json, "prefix") or "").strip().upper()
        if prefix not in ("C",) and not prefix.startswith("C"):
            return None
        return to_float(vlm_field(self.raw_json, "base_value"))
