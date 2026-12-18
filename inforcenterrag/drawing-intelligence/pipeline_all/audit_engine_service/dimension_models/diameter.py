# -*- coding: utf-8 -*-
"""直径标注模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar, Optional

from .typing_compat import Self

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId
from .parse_utils import RE_DIAMETER, is_vlm_tolerance, match_float, normalize_text, to_float, vlm_field
from .registry import register_model


@register_model
@dataclass
class DiameterModel(DimensionAnnotationBase):
    """
    直径标注模型（Φ / ∅ / ⌀）。

    对应属性池 ``diameter``；规则参数 ``diameter_value``。
    可与 ``dimension_tolerance`` 等属性同时出现在同一标注行。
    """

    attribute_id: ClassVar[AttributeId] = AttributeId.DIAMETER

    diameter_value: Optional[float] = field(
        default=None,
        metadata={
            "description": (
                "直径数值（mm 或与图纸一致的单位），不含 Φ 前缀与公差后缀。"
                "由 ``parse()`` 从 raw_text 或 raw_json.base_value 解析填入。"
            )
        },
    )

    def parse(self) -> Self:
        """
        解析直径数值。

        策略
        ----
        1. 尺寸公差 VLM（``type=dimension``）的 ``prefix`` / ``base_value``（多标签共存时）；
        2. OCR / raw_text：``Φ`` 后数字。

        Returns
        -------
        DiameterModel
            自身；``diameter_value`` 与 ``parse_ok`` 已更新。
        """
        self._reset_parse()
        value = self._parse_from_vlm()
        if value is None:
            value = match_float(self.text_for_parse(), RE_DIAMETER)
        if value is not None:
            self.diameter_value = value
        return self._finalize_parse()

    def _parse_from_vlm(self) -> Optional[float]:
        """从尺寸公差 VLM 结果中读取带 Φ 前缀的 base_value（非独立直径 VLM 类型）。"""
        if not is_vlm_tolerance(self.raw_json):
            return None
        prefix = normalize_text(vlm_field(self.raw_json, "prefix") or "")
        base = vlm_field(self.raw_json, "base_value")
        if not base:
            return None
        if prefix and "Φ" not in prefix and "SΦ" not in prefix.upper().replace(" ", ""):
            if "Φ" not in normalize_text(self.text_for_parse()):
                return None
        return to_float(base)
