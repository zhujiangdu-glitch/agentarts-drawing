# -*- coding: utf-8 -*-
"""一般线性尺寸数字模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar, Optional

from .typing_compat import Self

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId
from .parse_utils import is_vlm_tolerance, parse_linear_value, to_float, vlm_field
from .registry import register_model


@register_model
@dataclass
class LinearDimensionModel(DimensionAnnotationBase):
    """
    一般线性尺寸数字模型（纯数字，或纯数字 + min/max 极限后缀）。

    对应属性池 ``linear_dimension``；规则参数 ``linear_value``。
    表示无 Φ/R 等前缀的长度、距离等基本尺寸数字。
    """

    attribute_id: ClassVar[AttributeId] = AttributeId.LINEAR_DIMENSION

    linear_value: Optional[float] = field(
        default=None,
        metadata={
            "description": (
                "线性尺寸数值。"
                "OCR 典型形态为整行纯数字或小数，如 50、12.5；"
                "或带 min/max 极限后缀，如 3.56min、7max。"
            )
        },
    )

    def parse(self) -> Self:
        """
        解析线性尺寸数值。

        策略
        ----
        1. OCR：整行纯数字 / 小数，或数字 + min/max；
        2. 尺寸公差 VLM 的 ``base_value``（仅当 prefix 为空且多标签共存时）。

        Returns
        -------
        LinearDimensionModel
            自身；``linear_value`` 与 ``parse_ok`` 已更新。
        """
        self._reset_parse()
        value = parse_linear_value(self.text_for_parse())
        if value is None:
            value = self._parse_from_vlm()
        if value is not None:
            self.linear_value = value
        return self._finalize_parse()

    def _parse_from_vlm(self) -> Optional[float]:
        """从尺寸公差 VLM 结果读取无 prefix 的 base_value。"""
        if not is_vlm_tolerance(self.raw_json):
            return None
        prefix = (vlm_field(self.raw_json, "prefix") or "").strip()
        if prefix:
            return None
        return to_float(vlm_field(self.raw_json, "base_value"))
