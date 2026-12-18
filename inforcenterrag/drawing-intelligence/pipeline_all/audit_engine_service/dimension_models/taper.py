# -*- coding: utf-8 -*-
"""锥度标注模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar, Optional

from .typing_compat import Self

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId
from .parse_utils import (
    RatioAnnotationSpec,
    is_vlm_taper,
    parse_ratio_annotation_from_vlm,
    parse_taper_spec,
)
from .registry import register_model


@register_model
@dataclass
class TaperModel(DimensionAnnotationBase):
    """
    锥度标注模型（△ 符号 + 比例）。

    对应属性池 ``taper``。
    VLM ``type=taper`` 时读 ``ratio`` / ``direction``；
    OCR 典型形态为 ``△1:5``、``锥度 1:10``、``C1:5``。
    """

    attribute_id: ClassVar[AttributeId] = AttributeId.TAPER

    taper_value: Optional[float] = field(
        default=None,
        metadata={
            "description": "锥度比值（分子/分母），如 1:10 → 0.1。"
        },
    )
    ratio_numerator: Optional[float] = field(
        default=None,
        metadata={"description": "比例分子，如 1:5 中的 1。"},
    )
    ratio_denominator: Optional[float] = field(
        default=None,
        metadata={"description": "比例分母，如 1:5 中的 5。"},
    )
    direction: str = field(
        default="",
        metadata={
            "description": "标注方向（箭头或方位词：左/右/上/下等）；无法识别时留空。"
        },
    )

    def parse(self) -> Self:
        """
        解析锥度比例、方向等字段。

        策略
        ----
        1. VLM ``type=taper``：读 ``ratio`` / ``direction``；
        2. OCR / raw_text：含 △、锥度字样或 C1:N 比例写法。

        Returns
        -------
        TaperModel
            自身；业务字段与 ``parse_ok`` 已更新。
        """
        self._reset_parse()
        if is_vlm_taper(self.raw_json):
            spec = parse_ratio_annotation_from_vlm(self.raw_json or {})
        else:
            spec = parse_taper_spec(self.text_for_parse())
        self._apply_spec(spec)
        return self._finalize_parse()

    def _apply_spec(self, spec: RatioAnnotationSpec) -> None:
        if spec.ratio_value is not None:
            self.taper_value = spec.ratio_value
            self.ratio_numerator = spec.ratio_numerator
            self.ratio_denominator = spec.ratio_denominator
            self.direction = spec.direction
