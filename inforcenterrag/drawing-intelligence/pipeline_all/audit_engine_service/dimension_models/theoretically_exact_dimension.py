# -*- coding: utf-8 -*-
"""理论正确尺寸模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar, Optional

from .typing_compat import Self

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId
from .parse_utils import to_float, vlm_field, vlm_type
from .registry import register_model


@register_model
@dataclass
class TheoreticallyExactDimensionModel(DimensionAnnotationBase):
    """
    理论正确尺寸模型（方框包裹的数字，TED）。

    对应属性池 ``theoretically_exact_dimension``；规则参数 ``ted_value``。
    VLM type 为 ``ted`` 时 raw_json.value 可直接映射。
    """

    attribute_id: ClassVar[AttributeId] = AttributeId.THEORETICALLY_EXACT_DIMENSION

    ted_value: Optional[float] = field(
        default=None,
        metadata={
            "description": (
                "理论正确尺寸数值，不含方框线。"
                "加工以轮廓/形位公差为准，该值为理论精确值。"
            )
        },
    )

    def parse(self) -> Self:
        """
        解析理论正确尺寸数值。

        策略
        ----
        1. VLM ``type=ted`` 的 ``value``（主路径）；
        2. OCR 难以可靠识别方框，仅当 raw_text 为纯数字时兜底。

        Returns
        -------
        TheoreticallyExactDimensionModel
            自身；``ted_value`` 与 ``parse_ok`` 已更新。
        """
        self._reset_parse()
        value: Optional[float] = None
        if vlm_type(self.raw_json) == "ted":
            value = to_float(vlm_field(self.raw_json, "value"))
        if value is None and self.text_for_parse().strip():
            text = self.text_for_parse().strip()
            if text.replace(".", "", 1).isdigit():
                value = to_float(text)
        if value is not None:
            self.ted_value = value
        return self._finalize_parse()
