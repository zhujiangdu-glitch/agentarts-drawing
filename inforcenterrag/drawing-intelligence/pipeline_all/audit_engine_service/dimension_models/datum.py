# -*- coding: utf-8 -*-
"""基准符号模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar

from .typing_compat import Self

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId
from .parse_utils import (
    is_vlm_datum,
    normalize_datum_direction,
    parse_datum_letter,
    vlm_field,
)
from .registry import register_model


@register_model
@dataclass
class DatumModel(DimensionAnnotationBase):
    """
    基准符号模型（独立基准框，非形位公差框格第三格）。

    对应属性池 ``datum``；VLM ``type=datum`` 时字段与 ``default.yaml`` 输出
    schema 对齐（``letter`` / ``direction`` / ``raw_text``）。
    与 ``GeometricToleranceModel.datum``（框格内基准字母）语义区分。
    """

    attribute_id: ClassVar[AttributeId] = AttributeId.DATUM

    letter: str = field(
        default="",
        metadata={"description": "基准字母，如 A、B。"},
    )
    direction: str = field(
        default="",
        metadata={
            "description": (
                "三角形指引方向：上、下、左、右、倾斜；"
                "OCR 路径通常无法识别，留空。"
            )
        },
    )

    def parse(self) -> Self:
        """
        解析基准字母与指引方向。

        策略
        ----
        1. VLM ``type=datum``：读 ``letter`` / ``direction``；
        2. OCR：从 ``raw_text`` 提取单个大写字母。

        Returns
        -------
        DatumModel
            自身；业务字段与 ``parse_ok`` 已更新。
        """
        self._reset_parse()
        if is_vlm_datum(self.raw_json):
            self._parse_from_vlm()
        else:
            self._parse_from_ocr()

        return self._finalize_parse()

    def _parse_from_vlm(self) -> None:
        raw = self.raw_json or {}
        letter = vlm_field(raw, "letter") or vlm_field(raw, "raw_text") or ""
        self.letter = parse_datum_letter(letter) or letter.strip().upper()
        self.direction = normalize_datum_direction(vlm_field(raw, "direction") or "")

    def _parse_from_ocr(self) -> None:
        self.letter = parse_datum_letter(self.text_for_parse())
        self.direction = ""
