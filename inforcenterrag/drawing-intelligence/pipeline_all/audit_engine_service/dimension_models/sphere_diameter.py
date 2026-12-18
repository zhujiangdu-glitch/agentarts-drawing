# -*- coding: utf-8 -*-
"""球直径标注模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar, Optional

from .typing_compat import Self

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId
from .parse_utils import RE_SPHERE_DIAMETER, is_vlm_tolerance, match_float, to_float, vlm_field
from .registry import register_model


@register_model
@dataclass
class SphereDiameterModel(DimensionAnnotationBase):
    """
    球直径标注模型（SΦ + 数字）。

    对应属性池 ``sphere_diameter``；规则参数 ``sphere_diameter_value``。
    """

    attribute_id: ClassVar[AttributeId] = AttributeId.SPHERE_DIAMETER

    sphere_diameter_value: Optional[float] = field(
        default=None,
        metadata={
            "description": (
                "球直径数值，不含 SΦ 前缀。"
                "OCR 典型形态为 SΦ20。"
            )
        },
    )

    def parse(self) -> Self:
        """
        解析球直径数值。

        策略
        ----
        1. 尺寸公差 VLM 且 prefix 含 SΦ（多标签共存时）；
        2. OCR：``SΦ`` 后数字。

        Returns
        -------
        SphereDiameterModel
            自身；``sphere_diameter_value`` 与 ``parse_ok`` 已更新。
        """
        self._reset_parse()
        value = self._parse_from_vlm()
        if value is None:
            value = match_float(self.text_for_parse(), RE_SPHERE_DIAMETER)
        if value is not None:
            self.sphere_diameter_value = value
        return self._finalize_parse()

    def _parse_from_vlm(self) -> Optional[float]:
        """从尺寸公差 VLM 结果中读取 SΦ 前缀的 base_value。"""
        if not is_vlm_tolerance(self.raw_json):
            return None
        prefix = (vlm_field(self.raw_json, "prefix") or "").upper()
        if "SΦ" not in prefix and "Sφ" not in prefix:
            return None
        return to_float(vlm_field(self.raw_json, "base_value"))
