# -*- coding: utf-8 -*-
"""表面粗糙度标注模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar, Optional

from .typing_compat import Self

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId
from .parse_utils import (
    RE_ROUGHNESS_RA,
    RE_ROUGHNESS_RZ,
    is_vlm_roughness,
    match_float,
    parse_roughness_numeric,
    vlm_field,
)
from .registry import register_model


@register_model
@dataclass
class RoughnessModel(DimensionAnnotationBase):
    """
    表面粗糙度标注模型。

    对应属性池 ``roughness``；规则参数 ``roughness_value``。
    VLM ``type=roughness`` 时字段与 ``default.yaml`` 输出 schema 对齐。
    """

    attribute_id: ClassVar[AttributeId] = AttributeId.ROUGHNESS

    roughness_value: Optional[float] = field(
        default=None,
        metadata={"description": "粗糙度主数值（如 Ra 1.6 中的 1.6）。"},
    )
    parameter_type: str = field(
        default="",
        metadata={"description": "VLM 参数字母，如 Ra、Rz；无字母时为空串。"},
    )

    def parse(self) -> Self:
        """
        解析表面粗糙度数值。

        策略
        ----
        1. VLM ``type=roughness``：读 ``numeric_value``；
        2. OCR：``Ra`` / ``Rz`` + 数值。

        Returns
        -------
        RoughnessModel
            自身；业务字段与 ``parse_ok`` 已更新。
        """
        self._reset_parse()
        if is_vlm_roughness(self.raw_json):
            self._parse_from_vlm()
        else:
            self._parse_from_ocr()

        return self._finalize_parse()

    def _parse_from_vlm(self) -> None:
        raw = self.raw_json or {}
        self.parameter_type = (vlm_field(raw, "parameter_type") or "").strip()
        self.roughness_value = parse_roughness_numeric(vlm_field(raw, "numeric_value"))

    def _parse_from_ocr(self) -> None:
        value = match_float(self.text_for_parse(), RE_ROUGHNESS_RA)
        if value is None:
            value = match_float(self.text_for_parse(), RE_ROUGHNESS_RZ)
            if value is not None:
                self.parameter_type = "Rz"
        else:
            self.parameter_type = "Ra"
        self.roughness_value = value
