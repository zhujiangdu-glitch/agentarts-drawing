# -*- coding: utf-8 -*-
"""参考尺寸模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar, Optional

from .typing_compat import Self

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId
from .parse_utils import RE_REFERENCE, match_float, to_float, vlm_field, vlm_type
from .registry import register_model


@register_model
@dataclass
class ReferenceDimensionModel(DimensionAnnotationBase):
    """
    参考尺寸模型（括号包裹的数字）。

    对应属性池 ``reference_dimension``；规则参数 ``reference_value``。
    VLM type 为 ``reference_dim`` 时 raw_json.value 可直接映射。
    """

    attribute_id: ClassVar[AttributeId] = AttributeId.REFERENCE_DIMENSION

    reference_value: Optional[float] = field(
        default=None,
        metadata={
            "description": (
                "参考尺寸数值，不含外层括号。"
                "OCR 典型形态为 (50)、(12.5)；不参与加工，仅作参考。"
            )
        },
    )

    def parse(self) -> Self:
        """
        解析参考尺寸数值。

        策略
        ----
        1. VLM ``type=reference_dim`` 的 ``value``；
        2. OCR：括号包裹的数字。

        Returns
        -------
        ReferenceDimensionModel
            自身；``reference_value`` 与 ``parse_ok`` 已更新。
        """
        self._reset_parse()
        value: Optional[float] = None
        if vlm_type(self.raw_json) == "reference_dim":
            value = to_float(vlm_field(self.raw_json, "value"))
        if value is None:
            value = match_float(self.text_for_parse(), RE_REFERENCE)
        if value is not None:
            self.reference_value = value
        return self._finalize_parse()
