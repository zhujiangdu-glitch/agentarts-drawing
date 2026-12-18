# -*- coding: utf-8 -*-
"""放大图 / 局部视图名称模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar

from .typing_compat import Self

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId
from .parse_utils import (
    extract_view_scale,
    is_vlm_detail_view,
    normalize_view_name_hyphen,
    normalize_view_scale,
    parse_detail_view_name,
    vlm_field,
)
from .registry import register_model


@register_model
@dataclass
class DetailViewNameModel(DimensionAnnotationBase):
    """
    放大图 / 局部视图名称模型。

    对应属性池 ``detail_view_name``；VLM ``type=detail_view`` 时字段与
    ``default.yaml`` 输出 schema 对齐（``name`` / ``scale`` / ``raw_text``）。
    """

    attribute_id: ClassVar[AttributeId] = AttributeId.DETAIL_VIEW_NAME

    view_name: str = field(
        default="",
        metadata={"description": "局部放大图名称，如 I、IV、F。"},
    )
    scale: str = field(
        default="",
        metadata={"description": "视图比例，如 4:1；未标注时为空串。"},
    )

    def parse(self) -> Self:
        """
        解析放大图名称与比例。

        策略
        ----
        1. VLM ``type=detail_view``：读 ``name`` / ``scale``；
        2. OCR：从 ``raw_text`` 提取标识与比例。

        Returns
        -------
        DetailViewNameModel
            自身；业务字段与 ``parse_ok`` 已更新。
        """
        self._reset_parse()
        if is_vlm_detail_view(self.raw_json):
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
        self.view_name = parse_detail_view_name(text)
        self.scale = extract_view_scale(text)
