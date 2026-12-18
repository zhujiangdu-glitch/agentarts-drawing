# -*- coding: utf-8 -*-
"""剖视图名称模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar

from .typing_compat import Self

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId
from .parse_utils import (
    extract_view_scale,
    is_vlm_section_view,
    normalize_view_name_hyphen,
    normalize_view_scale,
    parse_section_view_name,
    vlm_field,
)
from .registry import register_model


@register_model
@dataclass
class SectionViewNameModel(DimensionAnnotationBase):
    """
    剖视图名称模型。

    对应属性池 ``section_view_name``；VLM ``type=section_view`` 时字段与
    ``default.yaml`` 输出 schema 对齐（``name`` / ``scale`` / ``raw_text``）。
    """

    attribute_id: ClassVar[AttributeId] = AttributeId.SECTION_VIEW_NAME

    view_name: str = field(
        default="",
        metadata={"description": "剖视图名称，如 A-A、B-B。"},
    )
    scale: str = field(
        default="",
        metadata={"description": "视图比例，如 1:2；未标注时为空串。"},
    )

    def parse(self) -> Self:
        """
        解析剖视图名称与比例。

        策略
        ----
        1. VLM ``type=section_view``：读 ``name`` / ``scale``；
        2. OCR：从 ``raw_text`` 提取字母对名称与比例。

        Returns
        -------
        SectionViewNameModel
            自身；业务字段与 ``parse_ok`` 已更新。
        """
        self._reset_parse()
        if is_vlm_section_view(self.raw_json):
            self._parse_from_vlm()
        else:
            self._parse_from_ocr()

        return self._finalize_parse()

    def _parse_from_vlm(self) -> None:
        raw = self.raw_json or {}
        name = vlm_field(raw, "name") or ""
        self.view_name = normalize_view_name_hyphen(name) if name else ""
        scale_raw = vlm_field(raw, "scale") or ""
        self.scale = normalize_view_scale(scale_raw) or extract_view_scale(self.text_for_parse())

    def _parse_from_ocr(self) -> None:
        text = self.text_for_parse() or ""
        self.view_name = parse_section_view_name(text)
        self.scale = extract_view_scale(text)
