# -*- coding: utf-8 -*-
"""形位公差模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar, Dict, List, Optional

from .typing_compat import Self

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId
from .parse_utils import (
    is_vlm_gdt,
    normalize_text,
    parse_gdt_tolerance_value,
    split_gdt_raw_text,
    vlm_type,
)
from .registry import register_model

# 形位公差中文特征名 → schema enum value（与审核规则 tolerance_feature 对齐）
GDT_FEATURE_LABEL_TO_VALUE: Dict[str, str] = {
    "直线度": "straightness",
    "平面度": "flatness",
    "圆度": "roundness",
    "圆柱度": "cylindricity",
    "线轮廓度": "profile_of_line",
    "面轮廓度": "profile_of_surface",
    "平行度": "parallelism",
    "垂直度": "perpendicularity",
    "倾斜度": "angularity",
    "位置度": "position",
    "同轴度": "concentricity",
    "对称度": "symmetry",
    "圆跳动": "circular_runout",
    "全跳动": "total_runout",
}


def gdt_feature_to_enum(feature_zh: str) -> str:
    """将 VLM/OCR 中文特征名转为 schema enum value。"""
    name = (feature_zh or "").strip()
    if not name:
        return ""
    if name in GDT_FEATURE_LABEL_TO_VALUE:
        return GDT_FEATURE_LABEL_TO_VALUE[name]
    for label, value in GDT_FEATURE_LABEL_TO_VALUE.items():
        if label in name or name in label:
            return value
    return ""


@register_model
@dataclass
class GeometricToleranceModel(DimensionAnnotationBase):
    """
    形位公差模型（几何公差框格）。

    对应属性池 ``geometric_tolerance``。
    框格原文存于基类 ``raw_text``（VLM ``raw_text`` 或 OCR ``符号|公差|基准`` 行）。
    """

    attribute_id: ClassVar[AttributeId] = AttributeId.GEOMETRIC_TOLERANCE

    feature: str = field(
        default="",
        metadata={"description": "形位公差特征中文名，如 平行度、同轴度。"},
    )
    tolerance_feature: str = field(
        default="",
        metadata={"description": "公差类型 enum value，与审核规则 schema 对齐，如 roundness。"},
    )
    tolerance: str = field(
        default="",
        metadata={"description": "公差值原文，如 0.01、Φ0.045。"},
    )
    tolerance_value: Optional[float] = field(
        default=None,
        metadata={"description": "公差数值部分（去除 Φ 等修饰）。"},
    )
    tolerance_has_diameter: bool = field(
        default=False,
        metadata={"description": "公差值是否带直径符号 Φ。"},
    )
    datum: str = field(
        default="",
        metadata={"description": "基准字母原文，如 A、A-B。"},
    )
    datums: List[str] = field(
        default_factory=list,
        metadata={"description": "基准字母拆分列表，如 [A, B]。"},
    )
    cells: List[str] = field(
        default_factory=list,
        metadata={"description": "raw_text 按 | 拆分后的各格内容。"},
    )
    frame_count: int = field(
        default=0,
        metadata={"description": "框格数量（cells 长度）。"},
    )

    def parse(self) -> Self:
        """
        解析形位公差结构化参数。

        策略
        ----
        1. VLM ``type=gdt``：读 feature / tolerance / datum；框格原文用基类 ``raw_text``；
        2. OCR：从 ``raw_text`` 解析 ``符号|公差|基准`` 形态。

        Returns
        -------
        GeometricToleranceModel
            自身；业务字段与 ``parse_ok`` 已更新。
        """
        self._reset_parse()
        if is_vlm_gdt(self.raw_json):
            self._parse_from_vlm()
        else:
            self._parse_from_text()
        return self._finalize_parse()

    def _has_gdt_info(self) -> bool:
        if not self.text_for_parse().strip():
            return False
        return bool(self.feature.strip() or self.tolerance.strip() or len(self.cells) >= 2)

    def _parse_from_vlm(self) -> None:
        raw = self.raw_json or {}
        item = self._first_gdt_item(raw)
        if item is None:
            return
        self.feature = (item.get("feature") or "").strip()
        self.tolerance = (item.get("tolerance") or "").strip()
        self.datum = (item.get("datum") or "").strip()
        if not self.raw_text.strip():
            self.raw_text = (item.get("raw_text") or "").strip()
            self._apply_trailing_note_split()
        self._finalize_fields()

    def _first_gdt_item(self, raw: dict) -> Optional[dict]:
        frames = raw.get("frames")
        if isinstance(frames, list) and frames:
            first = frames[0]
            return first if isinstance(first, dict) else None
        if vlm_type(raw) == "gdt":
            return raw
        return None

    def _parse_from_text(self) -> None:
        text = normalize_text(self.text_for_parse())
        if not text:
            return
        line = text.splitlines()[0].strip()
        if "|" not in line:
            return
        cells = split_gdt_raw_text(line)
        if len(cells) >= 2:
            self.tolerance = cells[1]
        if len(cells) >= 3:
            self.datum = cells[2]
        self._finalize_fields()

    def _finalize_fields(self) -> None:
        line = normalize_text(self.text_for_parse()).splitlines()[0].strip() if self.text_for_parse() else ""
        self.cells = split_gdt_raw_text(line)
        self.frame_count = len(self.cells)
        self.tolerance_value, self.tolerance_has_diameter = parse_gdt_tolerance_value(self.tolerance)
        if not self.tolerance and len(self.cells) >= 2:
            self.tolerance = self.cells[1]
            self.tolerance_value, self.tolerance_has_diameter = parse_gdt_tolerance_value(self.tolerance)
        if not self.datum and len(self.cells) >= 3:
            self.datum = self.cells[2]
        if self.datum:
            self.datums = [d.strip() for d in self.datum.replace("—", "-").split("-") if d.strip()]
        self.tolerance_feature = gdt_feature_to_enum(self.feature)
        if not self.tolerance_feature and self.cells:
            self.tolerance_feature = gdt_feature_to_enum(self.cells[0])
