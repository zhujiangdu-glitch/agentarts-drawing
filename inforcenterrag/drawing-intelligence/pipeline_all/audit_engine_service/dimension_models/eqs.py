# -*- coding: utf-8 -*-
"""均布（EQS）标注模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar, Optional

from .typing_compat import Self

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId
from .parse_utils import extract_eqs_value, has_eqs_marker
from .registry import register_model


@register_model
@dataclass
class EqsModel(DimensionAnnotationBase):
    """
    均布标注模型（EQS / 均布）。

    对应属性池 ``eqs``；规则参数 ``eqs_value``。
    EQS / 均布表示孔、槽等要素在同一组内等间距或等角度分布；
    可与孔标注、螺纹等属性多标签共存。
    """

    attribute_id: ClassVar[AttributeId] = AttributeId.EQS

    eqs_value: Optional[float] = field(
        default=None,
        metadata={
            "description": (
                "与 EQS/均布 标注绑定的间距或相关尺寸数值；"
                "原文未给出可解析数字时为 null。"
            )
        },
    )

    def parse(self) -> Self:
        """
        解析均布标记及可选数值。

        策略
        ----
        OCR / raw_text：识别 ``EQS`` 或「均布」标记；
        同行或紧邻的可解析数字写入 ``eqs_value``。

        Returns
        -------
        EqsModel
            自身；``eqs_value`` 与 ``parse_ok`` 已更新。
        """
        self._reset_parse()
        text = self.text_for_parse() or ""
        if has_eqs_marker(text):
            self.eqs_value = extract_eqs_value(text)
        return self._finalize_parse()
