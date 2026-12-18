# -*- coding: utf-8 -*-
"""未分类标注模型（分类兜底）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from .typing_compat import Self

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId
from .registry import register_model


@register_model
@dataclass
class UnclassifiedModel(DimensionAnnotationBase):
    """
    未分类标注模型。

    对应属性池 ``unclassified``（matcher ``fallback_only`` 兜底）。
    无子类专属业务字段；可见原文由基类 ``raw_text`` 承载。
    不参与规则编辑器数值审核。
    """

    attribute_id: ClassVar[AttributeId] = AttributeId.UNCLASSIFIED

    def parse(self) -> Self:
        """
        校验基类 ``raw_text`` 是否已由上游写入。

        Returns
        -------
        UnclassifiedModel
            自身；``parse_ok`` 随 ``raw_text`` 是否非空更新。
        """
        self._reset_parse()
        return self._finalize_parse()
