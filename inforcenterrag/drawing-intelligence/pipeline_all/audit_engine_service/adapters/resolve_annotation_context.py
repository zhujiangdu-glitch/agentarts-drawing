# -*- coding: utf-8 -*-
"""标注子类型上下文解析（供模型审核过滤与代码审核复用）。

稳定入口：调用方只依赖本模块函数，勿直接散落 import 各 HoleModel / GeometricToleranceModel。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple, Union

from audit_engine_service.adapters.di_dimension_parse import (
    normalize_attribute_id,
    parse_dimension_row,
)
from audit_engine_service.audit.matcher import ANNOTATION_CONTEXT_FIELD, rule_applies

# 有子类型过滤语义的尺寸类型（与审核 schema enum_value / matcher 对齐）
SUBTYPE_DIMENSION_IDS = frozenset(ANNOTATION_CONTEXT_FIELD.keys())


def _as_annotation_type(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    value = str(raw.get("value") or "").strip()
    if not value:
        return None
    return {
        "id": str(raw.get("id") or ""),
        "label_zh": str(raw.get("label_zh") or ""),
        "value": value,
        "parentField": str(raw.get("parentField") or ""),
    }


def resolve_annotation_context(
    attribute_id: str,
    *,
    raw_text: str = "",
    vlm_json: Any = None,
    source: str = "OCR",
    confidence: float = 0.0,
    bbox: Optional[List[float]] = None,
    summary: str = "",
    attribute_ids: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    解析单条标注的子类型上下文。

    Returns
    -------
    dict
        field: 上下文字段名（如 tolerance_feature）；无子类型类型则为 ""
        value: 单值字符串；孔 / 尺寸公差为多标签逗号拼接，亦可看 values / params
        values: 多值时的列表（孔 feature_kinds、尺寸公差 tolerance_kinds）；单值时为 [value] 或 []
        params: 完整 business_fields
        parse_ok: 参数提取是否成功
        parse_errors: 错误列表
        attribute_id / normalized_attribute_id
    """
    dim_id = normalize_attribute_id(attribute_id)
    ids = list(attribute_ids or ([attribute_id] if attribute_id else []))
    if attribute_id and attribute_id not in ids:
        ids = [attribute_id, *ids]
    row = {
        "attribute_ids": ids or [attribute_id],
        "content": raw_text or "",
        "vlm_json": vlm_json,
        "source": source or "OCR",
        "confidence": confidence,
        "bbox": bbox,
        "summary": summary or "",
        "index": 0,
        "region": "",
    }
    parsed_list = parse_dimension_row(row)
    # 优先取与目标 attribute_id 对应的一条
    chosen: Optional[Dict[str, Any]] = None
    for item in parsed_list:
        if normalize_attribute_id(str(item.get("normalized_attribute_id") or "")) == dim_id:
            chosen = item
            break
    if chosen is None and parsed_list:
        chosen = parsed_list[0]
    if chosen is None:
        return {
            "attribute_id": attribute_id,
            "normalized_attribute_id": dim_id,
            "field": ANNOTATION_CONTEXT_FIELD.get(dim_id, ""),
            "value": "",
            "values": [],
            "params": {},
            "parse_ok": False,
            "parse_errors": ["无解析结果"],
        }

    params = dict(chosen.get("params") or {})
    field = ANNOTATION_CONTEXT_FIELD.get(dim_id, "")
    values: List[str] = []
    value = ""
    if dim_id == "hole":
        raw_kinds = params.get("feature_kinds") or []
        if isinstance(raw_kinds, list):
            values = [str(x).strip() for x in raw_kinds if str(x).strip()]
        value = ",".join(values)
    elif field:
        raw_v = params.get(field)
        # 列表字段（如 dimension_tolerance.tolerance_kinds）与孔同形：多标签可并存
        if isinstance(raw_v, list):
            values = [str(x).strip() for x in raw_v if str(x).strip()]
            value = ",".join(values)
        else:
            value = "" if raw_v is None else str(raw_v).strip()
            if value:
                values = [value]

    return {
        "attribute_id": str(chosen.get("attribute_id") or attribute_id),
        "normalized_attribute_id": dim_id,
        "field": field,
        "value": value,
        "values": values,
        "params": params,
        "parse_ok": bool(chosen.get("parse_ok")),
        "parse_errors": list(chosen.get("parse_errors") or []),
    }


def resolve_context_from_annotation(ann: Any, *, dimension_type_id: str = "") -> Dict[str, Any]:
    """从 AnnotationRecord 或 dict 解析子类型上下文。"""
    if hasattr(ann, "to_dict"):
        data = ann.to_dict()
    elif isinstance(ann, dict):
        data = ann
    else:
        data = {
            "attribute_ids": getattr(ann, "attribute_ids", None) or [],
            "content": getattr(ann, "content", "") or "",
            "vlm_json": getattr(ann, "vlm_json", None),
            "source": getattr(ann, "source", "OCR") or "OCR",
            "confidence": getattr(ann, "confidence", 0.0) or 0.0,
            "bbox": getattr(ann, "bbox", None),
            "vlm_summary": getattr(ann, "vlm_summary", "") or "",
            "class_name": getattr(ann, "class_name", "") or "",
        }

    attr_ids = [str(x).strip() for x in (data.get("attribute_ids") or []) if str(x).strip()]
    dim_id = normalize_attribute_id(dimension_type_id) if dimension_type_id else ""
    if not dim_id and attr_ids:
        dim_id = normalize_attribute_id(attr_ids[0])
    if not dim_id:
        dim_id = normalize_attribute_id(str(data.get("class_name") or ""))

    return resolve_annotation_context(
        dim_id or (attr_ids[0] if attr_ids else ""),
        raw_text=str(data.get("content") or ""),
        vlm_json=data.get("vlm_json"),
        source=str(data.get("source") or "OCR"),
        confidence=float(data.get("confidence") or 0.0),
        bbox=data.get("bbox") if isinstance(data.get("bbox"), list) else None,
        summary=str(data.get("vlm_summary") or data.get("summary") or ""),
        attribute_ids=attr_ids or ([dim_id] if dim_id else None),
    )


def subtype_rule_applies(
    *,
    dimension_type_id: str,
    params: Dict[str, Any],
    annotation_type: Any,
) -> Tuple[bool, str]:
    """
    判断标注 params 是否满足规则子类型约束。

    无 annotation_type / value 为空 → 适用（不限子类型）。
    """
    anno = _as_annotation_type(annotation_type)
    if not anno:
        return True, ""
    dim_id = normalize_attribute_id(dimension_type_id)
    fake_rule = {
        "dimensionType": dim_id,
        "annotationType": anno,
    }
    return rule_applies(fake_rule, dim_id=dim_id, params=params or {})


def classify_annotation_for_subtype_rule(
    ann: Any,
    *,
    dimension_type_id: str,
    annotation_type: Any,
) -> Dict[str, Any]:
    """
    审前分类：是否送模型 / 是否 SKIP。

    Returns
    -------
    dict
        action: "audit" | "skip" | "audit_all"（规则未指定子类型）
        reason: 跳过原因（action=skip 时）
        context: resolve_annotation_context 结果
    """
    anno = _as_annotation_type(annotation_type)
    ctx = resolve_context_from_annotation(ann, dimension_type_id=dimension_type_id)
    if not anno:
        return {"action": "audit_all", "reason": "", "context": ctx}

    dim_id = normalize_attribute_id(dimension_type_id) or str(ctx.get("normalized_attribute_id") or "")
    if dim_id not in SUBTYPE_DIMENSION_IDS:
        # 规则带了子类型但该大类无上下文字段：保守跳过，避免误审
        return {
            "action": "skip",
            "reason": f"目标类型 {dim_id or '—'} 不支持子类型过滤",
            "context": ctx,
        }

    if not ctx.get("parse_ok") and not (ctx.get("params") or {}):
        label = anno.get("label_zh") or anno.get("value")
        return {
            "action": "skip",
            "reason": f"无法解析标注子类型（规则要求 {label}）",
            "context": ctx,
        }

    ok, reason = subtype_rule_applies(
        dimension_type_id=dim_id,
        params=dict(ctx.get("params") or {}),
        annotation_type=anno,
    )
    if ok:
        return {"action": "audit", "reason": "", "context": ctx}

    return {
        "action": "skip",
        "reason": reason or "标注类型不匹配",
        "context": ctx,
    }
