# -*- coding: utf-8 -*-
"""球半径标注模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar, Optional

from .typing_compat import Self

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId
from .parse_utils import RE_SPHERE_RADIUS, is_vlm_tolerance, match_float, to_float, vlm_field
from .registry import register_model


@register_model
@dataclass
class SphereRadiusModel(DimensionAnnotationBase):
    """
    球半径标注模型（SR + 数字）。

    对应属性池 ``sphere_radius``；规则参数 ``sphere_radius_value``。
    """

    attribute_id: ClassVar[AttributeId] = AttributeId.SPHERE_RADIUS

    sphere_radius_value: Optional[float] = field(
        default=None,
        metadata={
            "description": (
                "球半径数值，不含 SR 前缀。"
                "OCR 典型形态为 SR10。"
            )
        },
    )

    def parse(self) -> Self:
        """
        解析球半径数值。

        策略
        ----
        1. 尺寸公差 VLM 且 prefix 含 SR（多标签共存时）；
        2. OCR：``SR`` 后数字。

        Returns
        -------
        SphereRadiusModel
            自身；``sphere_radius_value`` 与 ``parse_ok`` 已更新。
        """
        self._reset_parse()
        value = self._parse_from_vlm()
        if value is None:
            value = match_float(self.text_for_parse(), RE_SPHERE_RADIUS)
        if value is not None:
            self.sphere_radius_value = value
        return self._finalize_parse()

    def _parse_from_vlm(self) -> Optional[float]:
        """从尺寸公差 VLM 结果中读取 SR 前缀的 base_value。"""
        if not is_vlm_tolerance(self.raw_json):
            return None
        prefix = (vlm_field(self.raw_json, "prefix") or "").upper()
        if "SR" not in prefix:
            return None
        return to_float(vlm_field(self.raw_json, "base_value"))
