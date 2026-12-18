# -*- coding: utf-8 -*-
"""螺纹标注模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, ClassVar, Mapping, Optional

from .typing_compat import Self

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId
from .parse_utils import (
    extract_thread_nominal,
    extract_thread_pitch,
    extract_thread_series,
    extract_thread_tolerance,
    is_vlm_hole,
    thread_spec_text_candidates,
    vlm_field,
)
from .registry import register_model


@register_model
@dataclass
class ThreadModel(DimensionAnnotationBase):
    """
    螺纹规格模型（M、Rc、Rp 等）。

    对应属性池 ``thread``；规则参数 ``thread_value``（公称直径尺寸整数，如 M8 → 8）。
    可与孔标注、尺寸公差等属性同时出现在同一标注行。
    """

    attribute_id: ClassVar[AttributeId] = AttributeId.THREAD

    thread_value: Optional[int] = field(
        default=None,
        metadata={
            "description": (
                "公称直径尺寸整数部分，如 M8 → 8、M12×1.25 → 12、Rc1/8 → 1。"
            )
        },
    )
    thread_series: str = field(
        default="",
        metadata={"description": "螺纹系列：M（公制）、Rc/Rp（管螺纹）。"},
    )
    pitch: Optional[float] = field(
        default=None,
        metadata={"description": "细牙螺距；粗牙或未标注时为 None。"},
    )
    thread_tolerance: str = field(
        default="",
        metadata={"description": "螺纹公差带，如 6H、6g。"},
    )

    def parse(self) -> Self:
        """
        解析螺纹规格参数。

        策略
        ----
        1. 孔标注 VLM ``steps[]`` 中含 M/Rc/Rp 规格时（多标签共存）；
        2. OCR / raw_text 中含螺纹的行或全文。

        Returns
        -------
        ThreadModel
            自身；业务字段与 ``parse_ok`` 已更新。
        """
        self._reset_parse()
        spec_text = self._resolve_thread_spec_text()
        if spec_text:
            self._apply_thread_spec(spec_text)
        return self._finalize_parse()

    def _apply_thread_spec(self, text: str) -> None:
        self.thread_value = extract_thread_nominal(text)
        self.thread_series = extract_thread_series(text)
        self.pitch = extract_thread_pitch(text)
        self.thread_tolerance = extract_thread_tolerance(text)

    def _resolve_thread_spec_text(self) -> str:
        hole_text = self._thread_spec_from_hole_vlm()
        if hole_text:
            return hole_text
        for candidate in thread_spec_text_candidates(self.text_for_parse()):
            if extract_thread_nominal(candidate) is not None:
                return candidate
        return ""

    def _thread_spec_from_hole_vlm(self) -> str:
        """从孔标注 VLM 的 steps 中提取螺纹规格原文。"""
        if not is_vlm_hole(self.raw_json):
            return ""
        steps = self.raw_json.get("steps")
        if not isinstance(steps, list):
            return self._thread_spec_from_hole_flat(self.raw_json)

        for item in steps:
            if not isinstance(item, dict):
                continue
            for key in ("specification", "line_text", "modifier", "depth"):
                val = str(item.get(key) or "")
                if extract_thread_nominal(val) is not None:
                    return val
        return ""

    @staticmethod
    def _thread_spec_from_hole_flat(raw: Mapping[str, Any]) -> str:
        """兼容孔标注扁平 VLM 结构。"""
        for key in ("feature_text", "line_text", "counterbore_text", "modifier", "depth"):
            val = str(raw.get(key) or "")
            if extract_thread_nominal(val) is not None:
                return val
        qty_line = " ".join(
            p
            for p in (
                vlm_field(raw, "qty"),
                vlm_field(raw, "feature_text"),
                vlm_field(raw, "depth"),
            )
            if p
        )
        if extract_thread_nominal(qty_line) is not None:
            return qty_line
        return ""
