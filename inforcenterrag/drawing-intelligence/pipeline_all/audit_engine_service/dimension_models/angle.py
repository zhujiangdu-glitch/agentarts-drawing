# -*- coding: utf-8 -*-
"""角度标注模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar, Optional

from .typing_compat import Self

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId
from .parse_utils import parse_angle_degrees
from .registry import register_model


@register_model
@dataclass
class AngleModel(DimensionAnnotationBase):
    """
    角度标注模型（数字 + °，可选分 ′ / 秒 ″）。

    对应属性池 ``angle``；规则参数 ``angle_value``（十进制度）。
    支持 ``30°``、``2-30°``、``2处30°``、``28°46′``、``28°46′30″``。
    """

    attribute_id: ClassVar[AttributeId] = AttributeId.ANGLE

    angle_value: Optional[float] = field(
        default=None,
        metadata={
            "description": (
                "角度数值（十进制度）。"
                "度分秒写法换算为 度+分/60+秒/3600；"
                "OCR 典型形态为 30°、2°、2-30°、2处30°、28°46′。"
            )
        },
    )

    def parse(self) -> Self:
        """
        解析角度为十进制度。

        策略
        ----
        OCR / raw_text：度[°][分′][秒″]；含数量前缀时取角度部分并换算。

        Returns
        -------
        AngleModel
            自身；``angle_value`` 与 ``parse_ok`` 已更新。
        """
        self._reset_parse()
        value = parse_angle_degrees(self.text_for_parse())
        if value is not None:
            self.angle_value = value
        return self._finalize_parse()
