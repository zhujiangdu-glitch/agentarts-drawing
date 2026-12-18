# -*- coding: utf-8 -*-
"""半径标注模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar, Optional

from .typing_compat import Self

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId
from .parse_utils import RE_RADIUS, is_vlm_tolerance, match_float, normalize_text, to_float, vlm_field
from .registry import register_model


@register_model
@dataclass
class RadiusModel(DimensionAnnotationBase):
    """
    半径标注模型（R + 数字）。

    对应属性池 ``radius``；规则参数 ``radius_value``。
    不含 R 前缀；排除 Ra（粗糙度）、Rc/Rp（管螺纹）等非半径语义。
    """

    attribute_id: ClassVar[AttributeId] = AttributeId.RADIUS

    radius_value: Optional[float] = field(
        default=None,
        metadata={
            "description": (
                "半径数值，不含 R 前缀。"
                "OCR 典型形态为 R38；提取结果为 38.0。"
            )
        },
    )

    def parse(self) -> Self:
        """
        解析半径数值。

        策略
        ----
        1. 尺寸公差 VLM（``type=dimension``）且 prefix 为 R（非 SR，多标签共存时）；
        2. OCR：``R`` 后紧跟数字，排除 Ra/Rc/Rp。

        Returns
        -------
        RadiusModel
            自身；``radius_value`` 与 ``parse_ok`` 已更新。
        """
        self._reset_parse()
        value = self._parse_from_vlm()
        if value is None:
            text = normalize_text(self.text_for_parse())
            if not text.startswith(("Ra", "RC", "Rc", "RP", "Rp")):
                value = match_float(text, RE_RADIUS)
        if value is not None:
            self.radius_value = value
        return self._finalize_parse()

    def _parse_from_vlm(self) -> Optional[float]:
        """从尺寸公差 VLM 结果中读取 R 前缀的 base_value。"""
        if not is_vlm_tolerance(self.raw_json):
            return None
        prefix = (vlm_field(self.raw_json, "prefix") or "").strip().upper()
        if prefix.startswith("SR") or prefix.startswith("SΦ"):
            return None
        if prefix and prefix not in ("R", "r") and not prefix.startswith("R"):
            return None
        return to_float(vlm_field(self.raw_json, "base_value"))
