# -*- coding: utf-8 -*-
"""弧长标注模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar, Optional

from .typing_compat import Self

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId
from .parse_utils import RE_ARC, match_float
from .registry import register_model


@register_model
@dataclass
class ArcModel(DimensionAnnotationBase):
    """
    弧长标注模型（⌒ + 数字）。

    对应属性池 ``arc``；规则参数 ``arc_length``。
    """

    attribute_id: ClassVar[AttributeId] = AttributeId.ARC

    arc_length: Optional[float] = field(
        default=None,
        metadata={
            "description": (
                "弧长数值，不含 ⌒ 符号。"
                "OCR 典型形态为 ⌒120 或弧长符号与数字分列。"
            )
        },
    )

    def parse(self) -> Self:
        """
        解析弧长数值。

        策略
        ----
        OCR：``⌒`` 后数字（无专用 VLM 类型）。

        Returns
        -------
        ArcModel
            自身；``arc_length`` 与 ``parse_ok`` 已更新。
        """
        self._reset_parse()
        value = match_float(self.text_for_parse(), RE_ARC)
        if value is not None:
            self.arc_length = value
        return self._finalize_parse()
