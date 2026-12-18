# -*- coding: utf-8 -*-
"""从 HoleModel.segments 按 segment_type 解析存储层字段值。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

# 审核上下文 feature kind → segment_type
FEATURE_KIND_TO_SEGMENT: Dict[str, str] = {
    "through_hole": "through",
    "threaded_hole": "thread",
    "cylindrical_counterbore": "cylindrical_counterbore",
    "conical_counterbore": "conical_counterbore",
    "spot_face": "spot_face",
    # 旧规则兼容
    "counterbore": "cylindrical_counterbore",
}

HOLE_FEATURE_KIND_FIELD = "hole_feature_kind"
LEGACY_HOLE_MACHINING_TYPE_FIELD = "hole_machining_type"


def normalize_hole_feature_kind(value: str) -> str:
    v = str(value or "").strip()
    if v == "counterbore":
        return "cylindrical_counterbore"
    return v


def hole_feature_kinds(params: Dict[str, Any]) -> List[str]:
    raw = params.get("feature_kinds")
    if not isinstance(raw, list):
        return []
    return [normalize_hole_feature_kind(str(k)) for k in raw if k is not None and str(k).strip()]


def hole_has_feature_kind(params: Dict[str, Any], feature_kind: str) -> bool:
    expected = normalize_hole_feature_kind(feature_kind)
    return expected in hole_feature_kinds(params)


def iter_segments(params: Dict[str, Any]) -> List[Dict[str, Any]]:
    raw = params.get("segments")
    if not isinstance(raw, list):
        return []
    return [s for s in raw if isinstance(s, dict)]


def resolve_segment_field(
    params: Dict[str, Any],
    segment_type: str,
    field: str,
) -> Optional[Any]:
    """取第一个匹配 segment_type 且字段非空的分段值。"""
    st = str(segment_type or "").strip()
    fn = str(field or "").strip()
    if not st or not fn:
        return None
    for seg in iter_segments(params):
        if str(seg.get("segment_type") or "") != st:
            continue
        val = seg.get(fn)
        if val is not None and val != "":
            return val
    # 字段存在但为 0 / false 时仍应返回
    for seg in iter_segments(params):
        if str(seg.get("segment_type") or "") != st:
            continue
        if fn in seg:
            return seg.get(fn)
    return None


def resolve_canonical_value(
    params: Dict[str, Any],
    *,
    canonical_field: str,
    segment_type: Optional[str] = None,
    segment_field: Optional[str] = None,
) -> Optional[Any]:
    if segment_type and segment_field:
        return resolve_segment_field(params, segment_type, segment_field)
    if canonical_field in (HOLE_FEATURE_KIND_FIELD, LEGACY_HOLE_MACHINING_TYPE_FIELD, "feature_kinds"):
        kinds = hole_feature_kinds(params)
        return kinds if kinds else None
    return params.get(canonical_field)
