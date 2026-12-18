# -*- coding: utf-8 -*-
"""孔标注分段类型（HoleModel.segments 的多态子类）。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, ClassVar, Dict, List, Optional, Union

from .parse_utils import (
    extract_thread_nominal,
    extract_thread_series,
    extract_thread_tolerance,
    hole_depth_from_line,
    hole_extract_counterbore_angle,
    hole_extract_counterbore_diameter_conical,
    hole_extract_counterbore_diameter_cylindrical,
    hole_extract_diameter,
    hole_extract_fit_code,
    hole_is_thread_spec,
    hole_is_through_depth,
    hole_parse_depth,
)

# 与 dimension_parameter_schema.feature_kinds 对齐
KIND_THROUGH = "through_hole"
KIND_THREADED = "threaded_hole"
KIND_CYLINDRICAL_COUNTERBORE = "cylindrical_counterbore"
KIND_CONICAL_COUNTERBORE = "conical_counterbore"
KIND_SPOT_FACE = "spot_face"

ALL_FEATURE_KINDS = (
    KIND_THROUGH,
    KIND_THREADED,
    KIND_CYLINDRICAL_COUNTERBORE,
    KIND_CONICAL_COUNTERBORE,
    KIND_SPOT_FACE,
)

SEGMENT_THROUGH = "through"
SEGMENT_THREAD = "thread"
SEGMENT_CYLINDRICAL_COUNTERBORE = "cylindrical_counterbore"
SEGMENT_CONICAL_COUNTERBORE = "conical_counterbore"
SEGMENT_SPOT_FACE = "spot_face"
SEGMENT_OTHER = "other"

HoleSegment = Union[
    "ThroughHoleSegment",
    "ThreadedHoleSegment",
    "CylindricalCounterboreSegment",
    "ConicalCounterboreSegment",
    "SpotFaceSegment",
    "OtherHoleSegment",
]


def _step_text(step: Dict[str, str]) -> str:
    return " ".join(
        p
        for p in (
            step.get("modifier", ""),
            step.get("specification", ""),
            step.get("depth", ""),
            step.get("line_text", ""),
        )
        if p
    )


def _is_conical_counterbore_step(step: Dict[str, str]) -> bool:
    mod = step.get("modifier", "")
    blob = _step_text(step)
    return "锥" in mod or "⌵" in blob


def _is_cylindrical_counterbore_step(step: Dict[str, str]) -> bool:
    if _is_conical_counterbore_step(step):
        return False
    mod = step.get("modifier", "")
    blob = _step_text(step)
    return "柱" in mod or "沉孔" in mod or "⌴" in blob


def _is_spot_face_step(step: Dict[str, str]) -> bool:
    if _is_cylindrical_counterbore_step(step) or _is_conical_counterbore_step(step):
        return False
    mod = step.get("modifier", "")
    blob = _step_text(step)
    return any(k in mod or k in blob for k in ("锪孔", "锪平", "埋头"))


def _is_thread_step(step: Dict[str, str]) -> bool:
    spec = step.get("specification", "")
    lt = step.get("line_text", "")
    return hole_is_thread_spec(spec) or hole_is_thread_spec(lt)


def _is_through_step(step: Dict[str, str]) -> bool:
    if (
        _is_cylindrical_counterbore_step(step)
        or _is_conical_counterbore_step(step)
        or _is_spot_face_step(step)
        or _is_thread_step(step)
    ):
        return False
    return hole_extract_diameter(step.get("specification", "")) is not None or (
        hole_extract_diameter(step.get("line_text", "")) is not None
    )


def _detect_segment_type(step: Dict[str, str]) -> str:
    if _is_conical_counterbore_step(step):
        return SEGMENT_CONICAL_COUNTERBORE
    if _is_cylindrical_counterbore_step(step):
        return SEGMENT_CYLINDRICAL_COUNTERBORE
    if _is_spot_face_step(step):
        return SEGMENT_SPOT_FACE
    if _is_thread_step(step):
        return SEGMENT_THREAD
    if _is_through_step(step):
        return SEGMENT_THROUGH
    return SEGMENT_OTHER


def _step_diameter(step: Dict[str, str]) -> Optional[float]:
    return hole_extract_diameter(step.get("specification", "")) or hole_extract_diameter(
        step.get("line_text", "")
    )


def _step_depth(step: Dict[str, str]) -> Optional[float]:
    depth = hole_parse_depth(step.get("depth", ""))
    if depth is not None:
        return depth
    return hole_depth_from_line(step.get("line_text", ""))


def _line_fields(raw_step: Dict[str, str], index: int) -> Dict[str, Any]:
    return {
        "index": index,
        "modifier": raw_step.get("modifier", ""),
        "specification": raw_step.get("specification", ""),
        "depth": raw_step.get("depth", ""),
        "line_text": raw_step.get("line_text", ""),
    }


@dataclass
class HoleSegmentBase:
    """分段公共字段：对应图面一行规格原文。"""

    index: int
    modifier: str = ""
    specification: str = ""
    depth: str = ""
    line_text: str = ""

    segment_type: ClassVar[str] = SEGMENT_OTHER

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["segment_type"] = self.segment_type
        return data

    def has_parsed_content(self) -> bool:
        return False


@dataclass
class ThroughHoleSegment(HoleSegmentBase):
    """光孔分段：孔直径、公差带代号、孔深度；可与螺纹孔、沉孔、锪孔等分段组合。"""

    segment_type: ClassVar[str] = SEGMENT_THROUGH
    diameter: Optional[float] = None
    fit_code: Optional[str] = None
    depth_value: Optional[float] = None
    is_through: bool = False

    @classmethod
    def from_raw_step(cls, raw_step: Dict[str, str], index: int) -> ThroughHoleSegment:
        blob = _step_text(raw_step)
        seg = cls(**_line_fields(raw_step, index))
        diameter = _step_diameter(raw_step)
        if diameter is not None:
            seg.diameter = diameter
        fit_code = hole_extract_fit_code(blob)
        if fit_code:
            seg.fit_code = fit_code
        depth_value = _step_depth(raw_step)
        if depth_value is not None:
            seg.depth_value = depth_value
        elif hole_is_through_depth(raw_step.get("depth", "")):
            seg.is_through = True
        return seg

    def has_parsed_content(self) -> bool:
        return (
            self.diameter is not None
            or self.depth_value is not None
            or self.is_through
        )


@dataclass
class ThreadedHoleSegment(HoleSegmentBase):
    """螺纹孔分段：孔直径(M)、公差带代号、配合深度；总深度常在伴生光孔分段。"""

    segment_type: ClassVar[str] = SEGMENT_THREAD
    nominal: Optional[float] = None
    thread_series: Optional[str] = None
    tolerance_code: Optional[str] = None
    depth_value: Optional[float] = None
    is_through: bool = False

    @classmethod
    def from_raw_step(cls, raw_step: Dict[str, str], index: int) -> ThreadedHoleSegment:
        blob = _step_text(raw_step)
        seg = cls(**_line_fields(raw_step, index))
        nominal = extract_thread_nominal(blob)
        if nominal is not None:
            seg.nominal = nominal
            seg.thread_series = extract_thread_series(blob)
        tolerance = extract_thread_tolerance(blob)
        if tolerance:
            seg.tolerance_code = tolerance
        depth_value = _step_depth(raw_step)
        if depth_value is not None:
            seg.depth_value = depth_value
        elif hole_is_through_depth(raw_step.get("depth", "")):
            seg.is_through = True
        return seg

    def has_parsed_content(self) -> bool:
        return self.nominal is not None or bool(self.tolerance_code)


@dataclass
class CylindricalCounterboreSegment(HoleSegmentBase):
    """柱形沉孔分段：沉孔直径(⌴)、沉孔深度；孔直径/公差带常在先导光孔分段。"""

    segment_type: ClassVar[str] = SEGMENT_CYLINDRICAL_COUNTERBORE
    counterbore_diameter: Optional[float] = None
    counterbore_depth: Optional[float] = None

    @classmethod
    def from_raw_step(
        cls, raw_step: Dict[str, str], index: int
    ) -> CylindricalCounterboreSegment:
        blob = _step_text(raw_step)
        seg = cls(**_line_fields(raw_step, index))
        diameter = hole_extract_counterbore_diameter_cylindrical(blob) or _step_diameter(
            raw_step
        )
        if diameter is not None:
            seg.counterbore_diameter = diameter
        depth_value = _step_depth(raw_step)
        if depth_value is not None:
            seg.counterbore_depth = depth_value
        return seg

    def has_parsed_content(self) -> bool:
        return (
            self.counterbore_diameter is not None
            or self.counterbore_depth is not None
        )


@dataclass
class ConicalCounterboreSegment(HoleSegmentBase):
    """锥形沉孔分段：沉孔直径(⌵)、锥角(×度数)；孔直径/公差带常在先导光孔分段。"""

    segment_type: ClassVar[str] = SEGMENT_CONICAL_COUNTERBORE
    counterbore_diameter: Optional[float] = None
    counterbore_angle: Optional[float] = None

    @classmethod
    def from_raw_step(
        cls, raw_step: Dict[str, str], index: int
    ) -> ConicalCounterboreSegment:
        blob = _step_text(raw_step)
        seg = cls(**_line_fields(raw_step, index))
        diameter = hole_extract_counterbore_diameter_conical(blob) or _step_diameter(
            raw_step
        )
        if diameter is not None:
            seg.counterbore_diameter = diameter
        angle = hole_extract_counterbore_angle(blob)
        if angle is not None:
            seg.counterbore_angle = angle
        return seg

    def has_parsed_content(self) -> bool:
        return (
            self.counterbore_diameter is not None
            or self.counterbore_angle is not None
        )


@dataclass
class SpotFaceSegment(HoleSegmentBase):
    """锪孔分段：锪孔直径(⌴)；孔直径/公差带常在先导光孔分段。"""

    segment_type: ClassVar[str] = SEGMENT_SPOT_FACE
    spot_face_diameter: Optional[float] = None

    @classmethod
    def from_raw_step(cls, raw_step: Dict[str, str], index: int) -> SpotFaceSegment:
        blob = _step_text(raw_step)
        seg = cls(**_line_fields(raw_step, index))
        diameter = hole_extract_counterbore_diameter_cylindrical(blob) or _step_diameter(
            raw_step
        )
        if diameter is not None:
            seg.spot_face_diameter = diameter
        return seg

    def has_parsed_content(self) -> bool:
        return self.spot_face_diameter is not None


@dataclass
class OtherHoleSegment(HoleSegmentBase):
    """无法归入五类的规格行（通常仅深度/贯穿）。"""

    segment_type: ClassVar[str] = SEGMENT_OTHER
    depth_value: Optional[float] = None
    is_through: bool = False

    @classmethod
    def from_raw_step(cls, raw_step: Dict[str, str], index: int) -> OtherHoleSegment:
        seg = cls(**_line_fields(raw_step, index))
        depth_value = _step_depth(raw_step)
        if depth_value is not None:
            seg.depth_value = depth_value
        elif hole_is_through_depth(raw_step.get("depth", "")) or hole_is_through_depth(
            raw_step.get("line_text", "")
        ):
            seg.is_through = True
        return seg

    def has_parsed_content(self) -> bool:
        return self.depth_value is not None or self.is_through


_SEGMENT_BUILDERS = {
    SEGMENT_THROUGH: ThroughHoleSegment.from_raw_step,
    SEGMENT_THREAD: ThreadedHoleSegment.from_raw_step,
    SEGMENT_CYLINDRICAL_COUNTERBORE: CylindricalCounterboreSegment.from_raw_step,
    SEGMENT_CONICAL_COUNTERBORE: ConicalCounterboreSegment.from_raw_step,
    SEGMENT_SPOT_FACE: SpotFaceSegment.from_raw_step,
    SEGMENT_OTHER: OtherHoleSegment.from_raw_step,
}


def build_segment(raw_step: Dict[str, str], index: int) -> HoleSegment:
    """将单行规格转为对应类型的 segment 实例。"""
    segment_type = _detect_segment_type(raw_step)
    builder = _SEGMENT_BUILDERS[segment_type]
    return builder(raw_step, index)


def classify_hole_feature_kinds(segments: List[HoleSegment]) -> List[str]:
    """根据 segments 判定本条标注具备哪些孔特征种类（可并存）。"""
    found: List[str] = []
    if any(isinstance(s, ThreadedHoleSegment) for s in segments):
        found.append(KIND_THREADED)
    if any(isinstance(s, CylindricalCounterboreSegment) for s in segments):
        found.append(KIND_CYLINDRICAL_COUNTERBORE)
    if any(isinstance(s, ConicalCounterboreSegment) for s in segments):
        found.append(KIND_CONICAL_COUNTERBORE)
    if any(isinstance(s, SpotFaceSegment) for s in segments):
        found.append(KIND_SPOT_FACE)
    if (
        any(isinstance(s, ThroughHoleSegment) for s in segments)
        or any(
            isinstance(s, OtherHoleSegment)
            and (s.depth_value is not None or s.is_through)
            for s in segments
        )
    ):
        found.append(KIND_THROUGH)
    elif not found:
        found.append(KIND_THROUGH)
    return found


def has_through_segments(segments: List[HoleSegment]) -> bool:
    return any(isinstance(s, ThroughHoleSegment) for s in segments) or any(
        isinstance(s, OtherHoleSegment) and (s.depth_value is not None or s.is_through)
        for s in segments
    )


def serialize_segments(segments: List[HoleSegment]) -> List[Dict[str, Any]]:
    return [seg.to_dict() for seg in segments]
