# -*- coding: utf-8 -*-
"""焊缝符号模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, ClassVar, Dict, List, Optional

from .typing_compat import Self

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId
from .parse_utils import (
    WeldSymbolSpec,
    apply_weld_symbol_spec,
    infer_weld_symbol_from_text,
    is_vlm_weld_symbol,
    parse_weld_symbol_from_vlm,
    validate_weld_symbol_structure,
    vlm_bool,
)
from .registry import register_model


@register_model
@dataclass
class WeldSymbolModel(DimensionAnnotationBase):
    """
    焊缝符号模型（按组成部分建模）。

    组成（均不可省略项须满足布局约束）
    ----
    1. 基准线：``solid_and_dashed``（实线+虚线）或 ``solid_only``（仅实线）；
    2. 基本符号：基准线上方 / 下方；
    3. 辅助符号（可选）：基本符号上 / 下方；
    4. 补充符号（可选）：基准线左侧头部 / 右侧尾部；
    5. 尺寸：相对基本符号的上 / 下 / 左 / 右，含类型与数值。

    VLM ``type=weld_symbol`` 时字段与 ``default.yaml`` 输出 schema 对齐。
    旧版仅含 ``is_valid`` 的 VLM 结果仍视为 ``parse_ok``，并尽量从
    ``raw_text`` / ``summary`` 补全字段。
    """

    attribute_id: ClassVar[AttributeId] = AttributeId.WELD_SYMBOL

    reference_line_type: str = field(
        default="",
        metadata={
            "description": (
                "基准线型式：solid_and_dashed（实线+虚线，情况1）或 "
                "solid_only（仅实线，情况2）。"
            )
        },
    )
    basic_symbol_above: str = field(
        default="",
        metadata={"description": "基准线上方的基本符号枚举值；无则为空串。"},
    )
    basic_symbol_below: str = field(
        default="",
        metadata={"description": "基准线下方的基本符号枚举值；无则为空串。"},
    )
    auxiliary_symbol_above: str = field(
        default="",
        metadata={"description": "基本符号上方的辅助符号；无则为空串。"},
    )
    auxiliary_symbol_below: str = field(
        default="",
        metadata={"description": "基本符号下方的辅助符号；无则为空串。"},
    )
    supplementary_symbol_head: str = field(
        default="",
        metadata={"description": "基准线左侧头部的补充符号；无则为空串。"},
    )
    supplementary_symbol_tail: str = field(
        default="",
        metadata={"description": "基准线右侧尾部的补充符号；无则为空串。"},
    )
    weld_dimensions: List[Dict[str, Any]] = field(
        default_factory=list,
        metadata={
            "description": (
                "尺寸列表，每项含 position（above/below/left/right）、"
                "dim_type、value、raw_text。"
            )
        },
    )
    dim_above_type: str = field(
        default="",
        metadata={"description": "基本符号上方尺寸类型；无则为空串。"},
    )
    dim_above_value: Optional[float] = field(
        default=None,
        metadata={"description": "基本符号上方尺寸数值。"},
    )
    dim_below_type: str = field(
        default="",
        metadata={"description": "基本符号下方尺寸类型；无则为空串。"},
    )
    dim_below_value: Optional[float] = field(
        default=None,
        metadata={"description": "基本符号下方尺寸数值。"},
    )
    dim_left_type: str = field(
        default="",
        metadata={"description": "基本符号左侧尺寸类型；无则为空串。"},
    )
    dim_left_value: Optional[float] = field(
        default=None,
        metadata={"description": "基本符号左侧尺寸数值。"},
    )
    dim_right_type: str = field(
        default="",
        metadata={"description": "基本符号右侧尺寸类型；无则为空串。"},
    )
    dim_right_value: Optional[float] = field(
        default=None,
        metadata={"description": "基本符号右侧尺寸数值。"},
    )

    def parse(self) -> Self:
        """
        解析焊缝符号各组成部分。

        策略
        ----
        1. VLM ``type=weld_symbol``：读结构化字段；``is_valid=false`` 失败；
        2. 旧版 VLM 仅 ``is_valid=true`` 时成功，并从 ``raw_text`` / ``summary`` 补全；
        3. OCR：从可见文本识别焊缝类型字样等。

        Returns
        -------
        WeldSymbolModel
            自身；业务字段与 ``parse_ok`` 已更新。
        """
        self._reset_parse()
        self.weld_dimensions = []
        for pos in ("above", "below", "left", "right"):
            setattr(self, f"dim_{pos}_type", "")
            setattr(self, f"dim_{pos}_value", None)

        if is_vlm_weld_symbol(self.raw_json):
            self._parse_from_vlm()
        else:
            self._parse_from_ocr()
        return self._finalize_parse()

    def _weld_spec_from_fields(self) -> WeldSymbolSpec:
        return WeldSymbolSpec(
            reference_line_type=self.reference_line_type,
            basic_symbol_above=self.basic_symbol_above,
            basic_symbol_below=self.basic_symbol_below,
            auxiliary_symbol_above=self.auxiliary_symbol_above,
            auxiliary_symbol_below=self.auxiliary_symbol_below,
            supplementary_symbol_head=self.supplementary_symbol_head,
            supplementary_symbol_tail=self.supplementary_symbol_tail,
            weld_dimensions=list(self.weld_dimensions),
        )

    def _parse_success_extra(self) -> bool:
        raw = self.raw_json or {}
        if is_vlm_weld_symbol(raw):
            valid = vlm_bool(raw, "is_valid")
            if valid is False:
                return False
            if valid is True:
                return True
        return validate_weld_symbol_structure(self._weld_spec_from_fields())

    def _apply_spec(self, spec: WeldSymbolSpec) -> None:
        apply_weld_symbol_spec(self, spec)

    def _parse_from_vlm(self) -> None:
        raw = self.raw_json or {}
        valid = vlm_bool(raw, "is_valid")
        if valid is False:
            return

        spec = parse_weld_symbol_from_vlm(raw)
        if not spec.reference_line_type and not (
            spec.basic_symbol_above or spec.basic_symbol_below
        ):
            spec = infer_weld_symbol_from_text(
                self.text_for_parse(),
                self.summary,
                spec,
            )
        self._apply_spec(spec)

    def _parse_from_ocr(self) -> None:
        spec = infer_weld_symbol_from_text(self.text_for_parse(), self.summary, WeldSymbolSpec())
        if spec.basic_symbol_above or spec.basic_symbol_below:
            self._apply_spec(spec)
