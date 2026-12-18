# -*- coding: utf-8 -*-
"""中心孔符号模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar, Optional

from .typing_compat import Self

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId
from .parse_utils import (
    CenterHoleSpec,
    has_center_hole_marker,
    parse_center_hole_spec,
)
from .registry import register_model


@register_model
@dataclass
class CenterHoleModel(DimensionAnnotationBase):
    """
    中心孔符号模型（GB/T 145 A/B/R/C 型）。

    对应属性池 ``center_hole``。
    A/B/R 型参数：导向孔直径 D、锥形孔端面直径 D1；
    C 型参数：螺纹代号、螺纹长度、锥形孔端面直径。
    """

    attribute_id: ClassVar[AttributeId] = AttributeId.CENTER_HOLE

    center_hole_type: str = field(
        default="",
        metadata={"description": "中心孔型式：type_a / type_b / type_r / type_c。"},
    )
    guide_hole_diameter_d: Optional[float] = field(
        default=None,
        metadata={"description": "导向孔直径 D（A/B/R 型）。"},
    )
    taper_end_face_diameter_d1: Optional[float] = field(
        default=None,
        metadata={"description": "锥形孔端面直径 D1（A/B/R 型）。"},
    )
    thread_designation: Optional[int] = field(
        default=None,
        metadata={"description": "螺纹代号数值部分（C 型，如 M10 → 10）。"},
    )
    thread_length: Optional[int] = field(
        default=None,
        metadata={"description": "螺纹长度 L（C 型）。"},
    )
    taper_end_face_diameter: Optional[float] = field(
        default=None,
        metadata={"description": "锥形孔端面直径（C 型）。"},
    )

    def parse(self) -> Self:
        """
        解析中心孔型式及尺寸参数。

        策略
        ----
        OCR / raw_text：识别「中心孔」字样或 GB/T 145 标准代号写法。

        Returns
        -------
        CenterHoleModel
            自身；业务字段与 ``parse_ok`` 已更新。
        """
        self._reset_parse()
        text = self.text_for_parse() or ""
        if has_center_hole_marker(text):
            spec = parse_center_hole_spec(text)
            self._apply_spec(spec)
        return self._finalize_parse()

    def _parse_success_extra(self) -> bool:
        return has_center_hole_marker(self.text_for_parse() or "")

    def _apply_spec(self, spec: CenterHoleSpec) -> None:
        self.center_hole_type = spec.center_hole_type
        self.guide_hole_diameter_d = spec.guide_hole_diameter_d
        self.taper_end_face_diameter_d1 = spec.taper_end_face_diameter_d1
        self.thread_designation = spec.thread_designation
        self.thread_length = spec.thread_length
        self.taper_end_face_diameter = spec.taper_end_face_diameter
