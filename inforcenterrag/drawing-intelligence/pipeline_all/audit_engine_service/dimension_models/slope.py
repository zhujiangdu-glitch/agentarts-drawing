# -*- coding: utf-8 -*-
"""斜度标注模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar, Optional

from .typing_compat import Self

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId
from .parse_utils import (
    RatioAnnotationSpec,
    is_vlm_slope,
    parse_ratio_annotation_from_vlm,
    parse_slope_spec,
)
from .registry import register_model


@register_model
@dataclass
class SlopeModel(DimensionAnnotationBase):
    """
    斜度标注模型（∠ 符号 + 比例）。

    对应属性池 ``slope``。
    VLM ``type=slope`` 时读 ``ratio`` / ``direction``；
    OCR 典型形态为 ``∠1:10``、``斜度 1:6``。
    与形位公差框格中的「倾斜度」特征区分。
    """

    attribute_id: ClassVar[AttributeId] = AttributeId.SLOPE

    slope_value: Optional[float] = field(
        default=None,
        metadata={
            "description": "斜度比值（分子/分母），如 1:10 → 0.1。"
        },
    )
    ratio_numerator: Optional[float] = field(
        default=None,
        metadata={"description": "比例分子，如 1:10 中的 1。"},
    )
    ratio_denominator: Optional[float] = field(
        default=None,
        metadata={"description": "比例分母，如 1:10 中的 10。"},
    )
    direction: str = field(
        default="",
        metadata={
            "description": "标注方向（箭头或方位词：左/右/上/下等）；无法识别时留空。"
        },
    )

    def parse(self) -> Self:
        """
        解析斜度比例、方向等字段。

        策略
        ----
        1. VLM ``type=slope``：读 ``ratio`` / ``direction``；
        2. OCR / raw_text：含 ∠、斜度字样及比例写法。

        Returns
        -------
        SlopeModel
            自身；业务字段与 ``parse_ok`` 已更新。
        """
        self._reset_parse()
        if is_vlm_slope(self.raw_json):
            spec = parse_ratio_annotation_from_vlm(self.raw_json or {})
        else:
            spec = parse_slope_spec(self.text_for_parse())
        self._apply_spec(spec)
        return self._finalize_parse()

    def _apply_spec(self, spec: RatioAnnotationSpec) -> None:
        if spec.ratio_value is not None:
            self.slope_value = spec.ratio_value
            self.ratio_numerator = spec.ratio_numerator
            self.ratio_denominator = spec.ratio_denominator
            self.direction = spec.direction
