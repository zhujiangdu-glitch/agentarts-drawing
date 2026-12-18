"""导出行字段格式化。

职责：
    将检测框坐标、VLM JSON 及各类别展示文本格式化为 CSV/导出所需的字符串形式。

在 pipeline 中的位置：
    由 organize.build_export_rows 在构建导出行时调用。
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Sequence

from .type_labels import lookup_type_label_zh

# VLM JSON type 与 YOLO class_name → 展示规则键（与 default.yaml 中有提示词的类别一致）
_VLM_DISPLAY_KIND: Dict[str, str] = {
    "hole": "hole",
    "孔标注": "hole",
    "dimension": "dimension",
    "尺寸公差": "dimension",
    "gdt": "gdt",
    "形位公差": "gdt",
    "roughness": "roughness",
    "表面粗糙度": "roughness",
    "section_view": "section_view",
    "剖视图名称": "section_view",
    "detail_view": "detail_view",
    "局部视图名称": "detail_view",
    "reference_dim": "reference_dim",
    "参考尺寸": "reference_dim",
    "ted": "ted",
    "理论正确尺寸": "ted",
    "weld_symbol": "weld_symbol",
    "焊缝符号": "weld_symbol",
    "datum": "datum",
    "基准": "datum",
}

# 新增类别时：在 _VLM_DISPLAY_KIND 加别名，并在此增加一条规则即可。
# 规则字段说明：
#   primary: 优先使用的单字段（如 raw_text）
#   fields: 按顺序拼接的非空字段
#   pair: 两字段组合（都有则空格连接，否则取有值者）
#   name_scale: name + scale
#   value_paren: (value)
#   literal_if: [字段名, 期望值, 展示文本]
#   array / item_primary / item_fields / array_sep: 数组项展示（如 hole.steps）
#   flat_fields: 无数组时的扁平回退字段（按序取首个非空）
_DISPLAY_SPECS: Dict[str, Dict[str, Any]] = {
    "hole": {
        "primary": "raw_text",
        "array": "steps",
        "item_primary": "line_text",
        "item_fields": ["modifier", "specification", "depth"],
        "flat_fields": ["raw_text", "line_text", "feature_text"],
        "array_sep": "\n",
    },
    "dimension": {
        "primary": "raw_text",
    },
    "gdt": {
        "primary": "raw_text",
        "fields": ["feature", "tolerance", "datum"],
        "array": "frames",
        "item_primary": "raw_text",
        "item_fields": ["feature", "tolerance", "datum"],
        "array_sep": "\n",
    },
    "roughness": {"primary": "raw_text", "pair": ["parameter_type", "numeric_value"]},
    "section_view": {"primary": "raw_text", "name_scale": True},
    "detail_view": {"primary": "raw_text", "name_scale": True},
    "reference_dim": {"primary": "raw_text", "value_paren": True},
    "ted": {"primary": "raw_text", "fields": ["value"]},
    "weld_symbol": {
        "primary": "raw_text",
        "pair": ["basic_symbol_above", "basic_symbol_below"],
    },
    "datum": {"primary": "raw_text", "fields": ["letter"]},
}


def format_detection_box(xyxy: Sequence[float]) -> str:
    """将检测框坐标格式化为 CSV 友好的逗号分隔字符串。"""
    if not xyxy or len(xyxy) < 4:
        return ""
    vals = [float(xyxy[i]) for i in range(4)]
    return ",".join(f"{v:.1f}" for v in vals)


def vlm_json_string(vlm: Optional[Dict[str, Any]]) -> str:
    """将 VLM 对象序列化为紧凑 JSON 字符串。"""
    if not vlm:
        return ""
    return json.dumps(vlm, ensure_ascii=False, separators=(",", ":"))


def _txt(val: Any) -> str:
    if val is None:
        return ""
    return str(val).strip()


def _join_fields(obj: Dict[str, Any], fields: Sequence[str]) -> str:
    return " ".join(_txt(obj.get(f)) for f in fields if _txt(obj.get(f)))


def _format_from_spec(vlm: Dict[str, Any], spec: Dict[str, Any]) -> str:
    """按展示规则从 VLM 对象生成可读原文。"""
    primary = spec.get("primary")
    if primary and _txt(vlm.get(primary)):
        return _txt(vlm.get(primary))

    fields = spec.get("fields")
    if fields:
        joined = _join_fields(vlm, fields)
        if joined:
            return joined

    pair = spec.get("pair")
    if pair:
        a, b = pair[0], pair[1]
        ta, tb = _txt(vlm.get(a)), _txt(vlm.get(b))
        if ta and tb:
            return f"{ta} {tb}"
        return tb or ta

    if spec.get("name_scale"):
        name = _txt(vlm.get("name"))
        scale = _txt(vlm.get("scale"))
        if name and scale:
            return f"{name} {scale}"
        return name or scale

    if spec.get("value_paren"):
        val = _txt(vlm.get("value"))
        return f"({val})" if val else ""

    literal_if = spec.get("literal_if")
    if literal_if:
        field, expect, text = literal_if[0], literal_if[1], literal_if[2]
        if vlm.get(field) == expect:
            return str(text)
        return ""

    array_key = spec.get("array")
    if array_key:
        lines: List[str] = []
        raw_arr = vlm.get(array_key)
        if isinstance(raw_arr, list):
            item_primary = spec.get("item_primary")
            item_fields = spec.get("item_fields") or []
            for item in raw_arr:
                if not isinstance(item, dict):
                    continue
                line = ""
                if item_primary and _txt(item.get(item_primary)):
                    line = _txt(item.get(item_primary))
                elif item_fields:
                    line = _join_fields(item, item_fields)
                if line:
                    lines.append(line)
        if lines:
            return str(spec.get("array_sep") or "\n").join(lines)

    flat_fields = spec.get("flat_fields")
    if flat_fields:
        for field in flat_fields:
            t = _txt(vlm.get(field))
            if t:
                return t

    return ""


def _resolve_vlm_display_kind(vlm: Dict[str, Any], class_name: str) -> str:
    """优先用 VLM JSON type，再回退 YOLO class_name。"""
    vlm_type = _txt(vlm.get("type")).lower()
    yolo_cls = _txt(class_name).lower()
    if vlm_type in _VLM_DISPLAY_KIND:
        return _VLM_DISPLAY_KIND[vlm_type]
    if yolo_cls in _VLM_DISPLAY_KIND:
        return _VLM_DISPLAY_KIND[yolo_cls]
    return vlm_type or yolo_cls


def vlm_json_content_text(
    vlm: Dict[str, Any],
    class_name: str = "",
    *,
    config_dir: Optional[str] = None,
) -> str:
    """导出行 content：优先 ``raw_text``，为空则回退 type 对应中文类别名。

    焊缝符号固定展示类别名，不使用 raw_text（上下基本类型见 vlm_json）。
    """
    if _resolve_vlm_display_kind(vlm, class_name) == "weld_symbol":
        return lookup_type_label_zh("weld_symbol", config_dir=config_dir) or "焊缝符号"

    raw = _txt(vlm.get("raw_text"))
    if raw:
        return raw

    vlm_type = _txt(vlm.get("type"))
    label = lookup_type_label_zh(vlm_type, config_dir=config_dir)
    if label:
        return label

    yolo_cls = _txt(class_name)
    label = lookup_type_label_zh(yolo_cls, config_dir=config_dir)
    if label:
        return label
    if yolo_cls in _VLM_DISPLAY_KIND:
        return yolo_cls
    if yolo_cls:
        return yolo_cls
    if vlm_type:
        return vlm_type.lower()
    return ""


def pdf_vlm_display_text(vlm: Dict[str, Any], class_name: str = "") -> str:
    """PDF 侧 content（同 ``vlm_json_content_text``）。"""
    return vlm_json_content_text(vlm, class_name)


def vlm_display_text(vlm: Dict[str, Any], class_name: str = "") -> str:
    """将 VLM 结构化结果转为人类可读的展示文本（DWG 等仍用类别规则拼接）。"""
    if not vlm:
        return ""

    kind = _resolve_vlm_display_kind(vlm, class_name)
    spec = _DISPLAY_SPECS.get(kind)
    if spec:
        text = _format_from_spec(vlm, spec)
        if text:
            return text

    return vlm_json_string(vlm)
