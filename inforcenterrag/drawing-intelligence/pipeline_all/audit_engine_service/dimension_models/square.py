# -*- coding: utf-8 -*-
"""正方形标注模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar, Optional

from .typing_compat import Self

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId
from .parse_utils import RE_SQUARE, match_float
from .registry import register_model


@register_model
@dataclass
class SquareModel(DimensionAnnotationBase):
    """
    正方形标注模型（□ + 边长数字）。

    对应属性池 ``square``；规则参数 ``square_side_length``。
    """

    attribute_id: ClassVar[AttributeId] = AttributeId.SQUARE

    square_side_length: Optional[float] = field(
        default=None,
        metadata={
            "description": (
                "正方形边长数值，不含 □ 符号。"
                "OCR 典型形态为 □15。"
            )
        },
    )

    def parse(self) -> Self:
        """
        解析正方形边长。

        策略
        ----
        OCR：``□`` 后数字（无专用 VLM 类型）。

        Returns
        -------
        SquareModel
            自身；``square_side_length`` 与 ``parse_ok`` 已更新。
        """
        self._reset_parse()
        value = match_float(self.text_for_parse(), RE_SQUARE)
        if value is not None:
            self.square_side_length = value
        return self._finalize_parse()
