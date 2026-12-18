# -*- coding: utf-8 -*-
"""孔标注模型。"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import Any, ClassVar, Dict, List, Optional

from .typing_compat import Self

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId
from .hole_segments import (
    ALL_FEATURE_KINDS,
    KIND_THREADED,
    KIND_THROUGH,
    HoleSegment,
    ThroughHoleSegment,
    build_segment,
    classify_hole_feature_kinds,
    has_through_segments,
    serialize_segments,
)
from .parse_utils import (
    RE_HOLE_OCR,
    hole_extract_diameter,
    hole_extract_qty,
    hole_is_thread_spec,
    hole_is_through_depth,
    hole_parse_depth,
    is_vlm_hole,
    normalize_text,
    vlm_field,
)
from .registry import register_model

# 兼容旧常量名
FEATURE_THROUGH = KIND_THROUGH
FEATURE_THREADED = KIND_THREADED
FEATURE_CYLINDRICAL_COUNTERBORE = "cylindrical_counterbore"
FEATURE_CONICAL_COUNTERBORE = "conical_counterbore"
FEATURE_SPOT_FACE = "spot_face"
ALL_FEATURES = ALL_FEATURE_KINDS


def _step_has_content(step: Dict[str, str]) -> bool:
    return bool(
        (step.get("modifier") or "").strip()
        or (step.get("specification") or "").strip()
        or (step.get("depth") or "").strip()
        or (step.get("line_text") or "").strip()
    )


def _is_depth_only_line(line: str) -> bool:
    """判断是否为仅含数值深度的单行（需合并到上一加工阶梯）。"""
    if not line.strip():
        return False
    if hole_is_through_depth(line):
        return False
    if hole_extract_diameter(line) is not None:
        return False
    if hole_is_thread_spec(line):
        return False
    if any(sym in line for sym in ("⌴", "⌵")):
        return False
    return hole_parse_depth(line) is not None


def _collect_raw_text_steps(text: str) -> List[Dict[str, str]]:
    """将 raw_text 按物理行拆为 step 列表，供 segment 解析复用。"""
    if not (text or "").strip():
        return []

    steps: List[Dict[str, str]] = []
    for raw_line in text.splitlines():
        line = normalize_text(raw_line.strip())
        if not line:
            continue
        if _is_depth_only_line(line):
            step = HoleModel._normalize_step(
                {"modifier": "", "specification": "", "depth": line, "line_text": line}
            )
        else:
            step = HoleModel._normalize_step(
                {"modifier": "", "specification": "", "depth": "", "line_text": line}
            )
        steps.append(step)
    return steps


def _merge_orphan_depth_steps(steps: List[Dict[str, str]]) -> List[Dict[str, str]]:
    if len(steps) < 2:
        return steps

    merged: List[Dict[str, str]] = []
    for step in steps:
        spec = (step.get("specification") or "").strip()
        mod = (step.get("modifier") or "").strip()
        depth = (step.get("depth") or "").strip()
        if merged and not spec and not mod and depth:
            prev = dict(merged[-1])
            if not (prev.get("depth") or "").strip():
                prev["depth"] = depth
                merged[-1] = HoleModel._normalize_step(prev)
                continue
        merged.append(step)
    return merged


def _merge_split_depth_steps(steps: List[Dict[str, str]]) -> List[Dict[str, str]]:
    if len(steps) < 2:
        return steps

    from .parse_utils import hole_parse_depth

    merged: List[Dict[str, str]] = []
    i = 0
    while i < len(steps):
        step = dict(steps[i])
        if i + 1 < len(steps) and not step.get("depth"):
            lt = step.get("line_text", "")
            if "↧" in lt or "↓" in lt or "⍒" in lt:
                nxt = steps[i + 1]
                orphan = (
                    nxt.get("depth")
                    or nxt.get("specification")
                    or nxt.get("line_text")
                    or ""
                )
                val = hole_parse_depth(str(orphan))
                if val is not None:
                    step["depth"] = str(val)
                    step = HoleModel._normalize_step(step)
                    merged.append(step)
                    i += 2
                    continue
        merged.append(step)
        i += 1
    return merged


@register_model
@dataclass
class HoleModel(DimensionAnnotationBase):
    """
    孔标注模型。

    解析结果以 ``segments``（五类 segment 子类 + 兜底 other）为权威结构；
    ``feature_kinds`` 由其推导。
    """

    attribute_id: ClassVar[AttributeId] = AttributeId.HOLE

    qty: Optional[int] = field(
        default=None,
        metadata={"description": "数量（可省略），常见格式 数字×。"},
    )
    segment_count: int = field(default=0, metadata={"description": "解析分段数。"})
    segments: List[HoleSegment] = field(
        default_factory=list,
        metadata={"description": "按行解析的分段列表（多态子类实例）。"},
    )
    feature_kinds: List[str] = field(
        default_factory=list,
        metadata={"description": "本条标注具备的孔特征种类 id 列表，可多项并存。"},
    )

    def parse(self) -> Self:
        self._reset_parse()
        self._clear_fields()

        raw_steps: List[Dict[str, str]] = []
        if is_vlm_hole(self.raw_json):
            raw_steps = self._collect_vlm_steps()
        else:
            raw_steps = self._collect_ocr_steps()

        if raw_steps:
            raw_steps = _merge_orphan_depth_steps(raw_steps)
            raw_steps = _merge_split_depth_steps(raw_steps)
            self._infer_qty(raw_steps)
            self.segments = [
                build_segment(step, index) for index, step in enumerate(raw_steps)
            ]
            self.segment_count = len(self.segments)
            self._derive_feature_kinds()
        return self._finalize_parse()

    def business_fields(self) -> Dict[str, Any]:
        """业务字段；segments 序列化为带 segment_type 的字典列表。"""
        base_names = {f.name for f in fields(DimensionAnnotationBase)}
        out: Dict[str, Any] = {}
        for f in fields(self):
            if f.name in base_names:
                continue
            val = getattr(self, f.name)
            if f.name == "segments":
                val = serialize_segments(val)
            out[f.name] = val
        return out

    def _parse_success_extra(self) -> bool:
        return any(seg.has_parsed_content() for seg in self.segments)

    def _clear_fields(self) -> None:
        self.segments = []
        self.segment_count = 0
        self.qty = None
        self.feature_kinds = []

    def _derive_feature_kinds(self) -> None:
        self.feature_kinds = classify_hole_feature_kinds(self.segments)
        if KIND_THREADED in self.feature_kinds and not has_through_segments(self.segments):
            if KIND_THROUGH in self.feature_kinds and not any(
                isinstance(seg, ThroughHoleSegment) and seg.has_parsed_content()
                for seg in self.segments
            ):
                self.feature_kinds = [k for k in self.feature_kinds if k != KIND_THROUGH]

    def _infer_qty(self, raw_steps: List[Dict[str, str]]) -> None:
        if self.qty is not None:
            return
        for step in raw_steps:
            for key in ("specification", "line_text"):
                qty = hole_extract_qty(step.get(key, ""))
                if qty is not None:
                    self.qty = qty
                    return
        if self.text_for_parse():
            qty = hole_extract_qty(self.text_for_parse().splitlines()[0])
            if qty is not None:
                self.qty = qty

    def _collect_vlm_steps(self) -> List[Dict[str, str]]:
        raw = self.raw_json or {}
        qty_raw = vlm_field(raw, "qty")
        if qty_raw:
            try:
                self.qty = int(float(qty_raw))
            except ValueError:
                self.qty = None

        raw_text = vlm_field(raw, "raw_text") or (self.raw_text or "")
        if raw_text.strip():
            steps = _collect_raw_text_steps(raw_text)
            if steps:
                return steps

        steps: List[Dict[str, str]] = []
        steps_raw = raw.get("steps")
        if isinstance(steps_raw, list):
            for item in steps_raw:
                if not isinstance(item, dict):
                    continue
                step = self._normalize_step(item)
                if _step_has_content(step):
                    steps.append(step)

        if steps:
            return steps

        flat = self._parse_vlm_flat(raw)
        if flat:
            return [flat]
        return []

    def _parse_vlm_flat(self, raw: dict) -> Optional[Dict[str, str]]:
        line_text = normalize_text(str(raw.get("line_text") or "").strip())
        if line_text:
            return self._normalize_step(
                {
                    "modifier": raw.get("counterbore_text") or raw.get("modifier") or "",
                    "specification": raw.get("feature_text") or "",
                    "depth": raw.get("depth") or "",
                    "line_text": line_text,
                }
            )
        spec = normalize_text(str(raw.get("feature_text") or "").strip())
        if not spec:
            return None
        return self._normalize_step(
            {
                "modifier": raw.get("counterbore_text") or raw.get("modifier") or "",
                "specification": spec,
                "depth": raw.get("depth") or "",
                "line_text": "",
            }
        )

    def _collect_ocr_steps(self) -> List[Dict[str, str]]:
        source_text = self.raw_text or ""
        if not source_text.strip():
            return []

        if "\n" in source_text or any(
            sym in source_text for sym in ("⌴", "⌵", "↧", "↓", "⍒")
        ) or hole_is_thread_spec(source_text):
            steps = _collect_raw_text_steps(source_text)
            if steps:
                return steps

        text = normalize_text(self.text_for_parse())
        compact = text.replace(" ", "")
        match = RE_HOLE_OCR.match(compact)
        if match:
            self.qty = int(match.group(1))
            spec_val = match.group(2)
            tail = (match.group(3) or "").strip()
            specification = f"Φ{spec_val}"
            depth = tail.lstrip("-").strip() or ""
            return [
                self._normalize_step(
                    {
                        "modifier": "",
                        "specification": specification,
                        "depth": depth,
                        "line_text": compact,
                    }
                )
            ]

        return _collect_raw_text_steps(source_text)

    @staticmethod
    def _normalize_step(item: Dict[str, Any]) -> Dict[str, str]:
        modifier = str(item.get("modifier") or "").strip()
        specification = normalize_text(str(item.get("specification") or "").strip())
        depth = str(item.get("depth") or "").strip()
        line_text = normalize_text(str(item.get("line_text") or "").strip())
        if not line_text:
            line_text = normalize_text(" ".join(p for p in (modifier, specification, depth) if p))
        return {
            "modifier": modifier,
            "specification": specification,
            "depth": depth,
            "line_text": line_text,
        }
