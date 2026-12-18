# -*- coding: utf-8 -*-
"""厚度标注模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar, Optional

from .typing_compat import Self

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId
from .parse_utils import RE_THICKNESS, RE_THICKNESS_ZH, is_vlm_tolerance, match_float, to_float, vlm_field
from .registry import register_model


@register_model
@dataclass
class ThicknessModel(DimensionAnnotationBase):
    """
    厚度标注模型（t + 数字）。

    对应属性池 ``thickness``；规则参数 ``thickness_value``。
    """

    attribute_id: ClassVar[AttributeId] = AttributeId.THICKNESS

    thickness_value: Optional[float] = field(
        default=None,
        metadata={
            "description": (
                "厚度数值，不含 t 前缀或「厚度」字样。"
                "OCR 典型形态为 t3、t=5、厚度 8。"
            )
        },
    )

    def parse(self) -> Self:
        """
        解析厚度数值。

        策略
        ----
        1. OCR：``t3``、``t=5``、``厚度 8``；
        2. 尺寸公差 VLM 且 prefix 含 t 时读 base_value（少见）。

        Returns
        -------
        ThicknessModel
            自身；``thickness_value`` 与 ``parse_ok`` 已更新。
        """
        self._reset_parse()
        value = match_float(self.text_for_parse(), RE_THICKNESS)
        if value is None:
            value = match_float(self.text_for_parse(), RE_THICKNESS_ZH)
        if value is None:
            value = self._parse_from_vlm()
        if value is not None:
            self.thickness_value = value
        return self._finalize_parse()

    def _parse_from_vlm(self) -> Optional[float]:
        """从尺寸公差 VLM 结果读取 t 前缀的 base_value。"""
        if not is_vlm_tolerance(self.raw_json):
            return None
        prefix = (vlm_field(self.raw_json, "prefix") or "").strip().lower()
        if prefix not in ("t", "t=") and not prefix.startswith("t"):
            return None
        return to_float(vlm_field(self.raw_json, "base_value"))
