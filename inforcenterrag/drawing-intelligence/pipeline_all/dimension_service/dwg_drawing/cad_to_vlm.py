"""将 CAD 结构化字段打包为 vlm_json 对象。

规则：
- ``vlm_json.type`` 与 CAD ``type`` 一致（不做类型映射）；
- CAD type 在 ``_VLM_FIELDS_BY_TYPE`` 中有定义 → 输出该 schema 的全部字段（含空占位）；
- 否则 → 仅 ``type`` + ``raw_text``。
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional

# 已知 VLM output_schema 类型 → 完整字段（与 default.yaml required_keys 对齐）
_VLM_FIELDS_BY_TYPE: Dict[str, tuple[str, ...]] = {
    "dimension": (
        "type",
        "raw_text",
    ),
    "gdt": ("type", "raw_text", "feature", "tolerance", "datum"),
    "hole": (
        "type",
        "raw_text",
        "qty",
        "feature_text",
        "depth",
        "counterbore_text",
        "line_text",
        "steps",
    ),
    "roughness": ("type", "raw_text", "parameter_type", "numeric_value", "texture_direction"),
    "section_view": ("type", "raw_text", "name", "scale"),
    "detail_view": ("type", "raw_text", "name", "scale"),
    "reference_dim": ("type", "raw_text", "value"),
    "ted": ("type", "raw_text", "value"),
    "taper": ("type", "raw_text", "ratio", "direction"),
    "slope": ("type", "raw_text", "ratio", "direction"),
    "weld_symbol": (
        "type",
        "raw_text",
        "basic_symbol_above",
        "basic_symbol_below",
    ),
    "datum": ("type", "raw_text", "letter", "direction"),
}

# 与 VLM output_schema string_fields 一致（标量统一为字符串）
_STRING_FIELDS_BY_TYPE: Dict[str, frozenset[str]] = {
    "dimension": frozenset({"raw_text"}),
    "gdt": frozenset({"raw_text", "feature", "tolerance", "datum"}),
    "hole": frozenset(
        {"raw_text", "qty", "feature_text", "depth", "counterbore_text", "line_text"}
    ),
    "roughness": frozenset({"raw_text", "parameter_type", "numeric_value", "texture_direction"}),
    "section_view": frozenset({"raw_text", "name", "scale"}),
    "detail_view": frozenset({"raw_text", "name", "scale"}),
    "reference_dim": frozenset({"raw_text", "value"}),
    "ted": frozenset({"raw_text", "value"}),
    "taper": frozenset({"raw_text", "ratio", "direction"}),
    "slope": frozenset({"raw_text", "ratio", "direction"}),
    "weld_symbol": frozenset(
        {
            "raw_text",
            "basic_symbol_above",
            "basic_symbol_below",
        }
    ),
    "datum": frozenset({"raw_text", "letter", "direction"}),
}

_BOOL_FIELDS = frozenset({"is_valid"})
_ARRAY_FIELDS = frozenset({"steps", "weld_dimensions", "frames"})

_EXPORT_ROW_META_KEYS = frozenset(
    {
        "xyxy",
        "source",
        "class_name",
        "content",
        "vlm_json",
        "detection_box",
        "summary",
        "confidence",
        "cad_categories",
        "cad_type",
        "symbol_label",
        "merge_origin",
        "dimension_attribute_ids",
        "dimension_attributes_zh",
        "dimension_attributes_en",
        "dimension_type",
        "index",
        "region",
        "artifact_tag",
    }
)

# 打包进 vlm_json 后从 export_row 顶层移除的 CAD 字段
STRUCTURED_ROW_KEYS_TO_STRIP = frozenset(
    {
        "raw_text",
        "type",
        "category",
        "prefix",
        "base_value",
        "fit_code",
        "upper_val",
        "lower_val",
        "value",
        "feature",
        "tolerance",
        "datum",
        "parameter_type",
        "numeric_value",
        "texture_direction",
        "name",
        "scale",
        "letter",
        "direction",
        "ratio",
        "qty",
        "feature_text",
        "depth",
        "counterbore_text",
        "line_text",
        "steps",
        "layer",
        "sourcetype",
        "frames",
    }
)

_RE_PAREN_VALUE = re.compile(r"\(\s*([^\)]+)\s*\)")


def _txt(val: Any) -> str:
    if val is None:
        return ""
    return str(val).strip()


def _is_empty(val: Any) -> bool:
    if val is None:
        return True
    if isinstance(val, str):
        return not val.strip()
    if isinstance(val, (list, dict)):
        return len(val) == 0
    return False


def _resolve_vlm_type(cad_type: str) -> str:
    """CAD type 原样作为 vlm_json.type（仅规范化大小写与 unknown）。"""
    key = _txt(cad_type).lower()
    if not key or key in {"unknown", "unk", "none"}:
        return ""
    return key


def _has_vlm_schema(vlm_type: str) -> bool:
    return vlm_type in _VLM_FIELDS_BY_TYPE



def _infer_reference_value(raw_text: str, extras: Dict[str, Any]) -> str:
    if not _is_empty(extras.get("value")):
        return _txt(extras.get("value"))
    m = _RE_PAREN_VALUE.search(_txt(raw_text))
    if m:
        return m.group(1).strip()
    return ""


def _field_value(vlm_type: str, key: str, val: Any, *, raw_text: str) -> Any:
    """按 VLM schema 输出字段值；缺失时保留类型默认值（空串 / false / []）。"""
    if key == "type":
        return vlm_type
    if key == "raw_text":
        return _txt(raw_text) or _txt(val)
    if key in _BOOL_FIELDS:
        if val is None or val == "":
            return False
        return bool(val)
    if key in _ARRAY_FIELDS:
        return val if isinstance(val, list) else []
    if key in _STRING_FIELDS_BY_TYPE.get(vlm_type, frozenset()):
        if _is_empty(val):
            return ""
        return _txt(val)
    if _is_empty(val):
        return ""
    return val


def _copy_vlm_fields(vlm_type: str, raw_text: str, extras: Dict[str, Any]) -> Dict[str, Any]:
    """已知 schema：全字段；未知 type：仅 type + raw_text。"""
    text = _txt(raw_text) or _txt(extras.get("raw_text"))
    if not _has_vlm_schema(vlm_type):
        return {"type": vlm_type, "raw_text": text}

    working = dict(extras)

    if vlm_type == "reference_dim" and _is_empty(working.get("value")):
        val = _infer_reference_value(text, working)
        if val:
            working["value"] = val

    field_names = _VLM_FIELDS_BY_TYPE[vlm_type]
    obj: Dict[str, Any] = {}
    for key in field_names:
        obj[key] = _field_value(vlm_type, key, working.get(key), raw_text=text)
    return obj


def build_vlm_object_from_cad(
    *,
    cad_type: str,
    raw_text: str,
    extras: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """由 CAD type + 字段组装 vlm_json 对象；无法结构化时返回 None。"""
    extras = dict(extras or {})
    vlm_type = _resolve_vlm_type(cad_type)
    text = _txt(raw_text) or _txt(extras.get("raw_text"))
    if not vlm_type and not text:
        return None
    if not vlm_type:
        return {"raw_text": text} if text else None
    obj = _copy_vlm_fields(vlm_type, text, extras)
    return obj if obj.get("raw_text") or len(obj) > 1 else None


def build_vlm_object_from_export_row(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """从分类前的 export_row（含 CAD 顶层字段）构建 vlm_json 对象。"""
    cad_type = _txt(row.get("cad_type") or row.get("type"))
    raw_text = _txt(row.get("raw_text") or row.get("content"))
    extras = {k: v for k, v in row.items() if k not in _EXPORT_ROW_META_KEYS}
    return build_vlm_object_from_cad(cad_type=cad_type, raw_text=raw_text, extras=extras)


def strip_structured_row_fields(row: Dict[str, Any]) -> None:
    """移除已收入 vlm_json 的 CAD 顶层字段，使导出行更接近 PDF 形态。"""
    for key in STRUCTURED_ROW_KEYS_TO_STRIP:
        row.pop(key, None)
