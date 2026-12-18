# -*- coding: utf-8 -*-
"""校验绘图区 LLM 输出并组装 condition。"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from .drawing_schema import find_subtype_enum_fields
from .user_facing import attach_missing_labels_zh, finalize_drawing_parse_reason, sanitize_llm_reason_zh


def _drawing_out_with_user_reason(
    out: Dict[str, Any],
    *,
    dim_type: Dict[str, Any],
    missing: List[str],
    llm_reason: str,
) -> Dict[str, Any]:
    out["reason"] = finalize_drawing_parse_reason(
        llm_reason,
        status=str(out.get("status") or "none"),
        condition=out.get("condition") if isinstance(out.get("condition"), dict) else None,
        dim_type=dim_type,
        missing=missing,
    )
    return attach_missing_labels_zh(out)

NO_VALUE_OPERATORS = frozenset({"empty", "not_empty"})


def _normalize_text(text: str) -> str:
    s = re.sub(r"\s+", "", str(text or ""))
    return re.sub(r"[，,。.；;：:]", "，", s).strip()


def _level1_params(dim_type: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [p for p in (dim_type.get("parameters") or []) if p.get("level") == 1]


def _audit_item_payload(param: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": param.get("id"),
        "label_zh": param.get("label_zh"),
        "kind": param.get("kind"),
        "level": param.get("level"),
        "type": param.get("type"),
    }


def _find_param_by_id(dim_type: Dict[str, Any], param_id: str) -> Optional[Dict[str, Any]]:
    if not param_id:
        return None
    return next((p for p in _level1_params(dim_type) if p.get("id") == param_id), None)


def _find_param_by_label(dim_type: Dict[str, Any], label: str) -> Optional[Dict[str, Any]]:
    normalized = _normalize_text(label)
    if not normalized:
        return None
    for p in _level1_params(dim_type):
        p_label = _normalize_text(p.get("label_zh") or "")
        if p_label == normalized or (p_label and p_label in normalized):
            return p
    return None


def _find_child_param(param: Dict[str, Any], audit_item_id: str, label: str = "") -> Optional[Dict[str, Any]]:
    children = param.get("children") or []
    if audit_item_id:
        hit = next((c for c in children if c.get("id") == audit_item_id), None)
        if hit:
            return hit
    normalized = _normalize_text(label)
    if not normalized:
        return None
    for child in children:
        c_label = _normalize_text(child.get("label_zh") or "")
        if c_label == normalized or (c_label and c_label in normalized):
            return child
    return None


def _resolve_enum_value_hint(dim_type: Dict[str, Any], hint: str) -> Optional[Dict[str, Any]]:
    normalized = _normalize_text(hint)
    if not normalized:
        return None
    for p in _level1_params(dim_type):
        if p.get("kind") != "enum_value":
            continue
        p_label = _normalize_text(p.get("label_zh") or "")
        if p_label == normalized or normalized in p_label or p_label in normalized:
            return p
    return None


def _operator_meta(op_id: str, operators: List[Dict[str, Any]]) -> Dict[str, str]:
    for op in operators:
        if op.get("id") == op_id:
            return {"id": op_id, "label_zh": str(op.get("label_zh") or op_id)}
    return {"id": op_id, "label_zh": op_id}


def _operator_applicable(op_id: str, param_type: str, operators: List[Dict[str, Any]]) -> bool:
    for op in operators:
        if op.get("id") != op_id:
            continue
        types = op.get("applicable_types") or op.get("types") or []
        if not types:
            return True
        if param_type in types:
            return True
        if param_type in ("float", "integer") and "number" in types:
            return True
    return op_id in NO_VALUE_OPERATORS


def _resolve_enum_values(param: Dict[str, Any], values: List[Any]) -> Tuple[List[Any], List[str]]:
    options = param.get("options") or []
    if not options:
        return values, [str(v) for v in values]
    resolved: List[Any] = []
    labels: List[str] = []
    for raw in values:
        hit = next(
            (
                o
                for o in options
                if str(o.get("value")) == str(raw) or str(o.get("label_zh")) == str(raw)
            ),
            None,
        )
        if hit:
            resolved.append(hit.get("value"))
            labels.append(str(hit.get("label_zh") or hit.get("value")))
        else:
            resolved.append(raw)
            labels.append(str(raw))
    return resolved, labels


def _parse_value(raw: Any, audit_param: Dict[str, Any]) -> Tuple[Any, Optional[List[str]]]:
    if raw is None:
        return None, None
    if isinstance(raw, list):
        if audit_param.get("type") == "enum":
            values, labels = _resolve_enum_values(audit_param, raw)
            return values, labels
        return raw, [str(v) for v in raw]
    if isinstance(raw, (int, float)):
        return raw, None
    text = str(raw).strip()
    if not text:
        return None, None
    if audit_param.get("type") == "enum":
        values, labels = _resolve_enum_values(audit_param, [text])
        return values[0] if len(values) == 1 else values, labels
    try:
        if "." in text:
            return float(text), None
        return int(text), None
    except ValueError:
        return text, None


def _build_condition(
    dim_type: Dict[str, Any],
    level1_param: Dict[str, Any],
    audit_param: Dict[str, Any],
    *,
    op_id: str,
    op_label: str,
    value: Any,
    value_labels: Optional[List[str]],
) -> Dict[str, Any]:
    condition: Dict[str, Any] = {
        "schema_version": 1,
        "dimensionType": dim_type.get("id"),
        "operator": {"id": op_id, "label_zh": op_label},
    }
    if level1_param.get("kind") == "enum_value":
        condition["annotationType"] = {
            "id": level1_param.get("id"),
            "label_zh": level1_param.get("label_zh"),
            "value": level1_param.get("value"),
        }
        condition["auditItem"] = _audit_item_payload(audit_param)
    else:
        condition["auditItem"] = _audit_item_payload(audit_param)
    if value is not None:
        condition["value"] = value
        if value_labels:
            condition["valueLabels"] = value_labels
    return condition


def _compose_drawing_condition(
    *,
    dim_type: Dict[str, Any],
    level1_param: Optional[Dict[str, Any]],
    audit_param: Optional[Dict[str, Any]],
    op_id: str,
    operators: List[Dict[str, Any]],
    value: Any = None,
    value_labels: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    """
    组装可回填的 condition。
    完整时含 operator；部分识别时尽量带回已解析字段，供前端半填。
    """
    if not dim_type.get("id"):
        return None

    if level1_param and audit_param and op_id:
        op_label = _operator_meta(op_id, operators).get("label_zh") or op_id
        return _build_condition(
            dim_type,
            level1_param,
            audit_param,
            op_id=op_id,
            op_label=op_label,
            value=value if op_id not in NO_VALUE_OPERATORS else None,
            value_labels=value_labels,
        )

    condition: Dict[str, Any] = {
        "schema_version": 1,
        "dimensionType": dim_type.get("id"),
    }

    if level1_param and level1_param.get("kind") == "enum_value":
        condition["annotationType"] = {
            "id": level1_param.get("id"),
            "label_zh": level1_param.get("label_zh"),
            "value": level1_param.get("value"),
        }
        if audit_param:
            condition["auditItem"] = _audit_item_payload(audit_param)
    elif audit_param:
        condition["auditItem"] = _audit_item_payload(audit_param)
    elif level1_param:
        condition["auditItem"] = _audit_item_payload(level1_param)

    if op_id:
        op_label = _operator_meta(op_id, operators).get("label_zh") or op_id
        condition["operator"] = {"id": op_id, "label_zh": op_label}
        if value is not None and op_id not in NO_VALUE_OPERATORS:
            condition["value"] = value
            if value_labels:
                condition["valueLabels"] = value_labels

    return condition


def _resolve_subtype_enum_field(
    dim_type: Dict[str, Any],
    param_id: str,
    *,
    preflight: Optional[Dict[str, Any]] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[Any]]:
    """解析 subtype_enum 的一级 enum field；若 LLM 误用 enum_value id 则回退到 parentField。"""
    level1 = _level1_params(dim_type)
    subtype_fields = find_subtype_enum_fields(level1)
    implied_value: Any = None

    field = _find_param_by_id(dim_type, param_id) if param_id else None
    if field and field.get("kind") == "field" and field.get("type") == "enum":
        return field, implied_value
    if field and field.get("kind") == "enum_value":
        parent_id = str(field.get("parentField") or "").strip()
        if parent_id:
            parent = _find_param_by_id(dim_type, parent_id)
            if parent:
                return parent, field.get("value")

    if len(subtype_fields) == 1:
        return subtype_fields[0], implied_value

    hint = str((preflight or {}).get("subtype_value_hint") or "").strip()
    if hint and subtype_fields:
        normalized = _normalize_text(hint)
        for sf in subtype_fields:
            for opt in sf.get("options") or []:
                label = _normalize_text(str(opt.get("label_zh") or ""))
                if label == normalized or normalized in label or label in normalized:
                    return sf, opt.get("value")
        enum_hit = _resolve_enum_value_hint(dim_type, hint)
        if enum_hit:
            parent_id = str(enum_hit.get("parentField") or "").strip()
            parent = _find_param_by_id(dim_type, parent_id) if parent_id else None
            if parent:
                return parent, enum_hit.get("value")

    return None, None


def _normalize_subtype_enum_operator(op_id: str) -> str:
    mapping = {"eq": "contains", "ne": "not_contains", "等于": "contains", "不等于": "not_contains"}
    return mapping.get(op_id, op_id)


def _normalize_subtype_enum_value(raw: Any) -> Any:
    if raw is None:
        return None
    if isinstance(raw, list):
        return raw
    return [raw]


def _validate_subtype_enum(
    llm_result: Dict[str, Any],
    *,
    dim_type: Dict[str, Any],
    operators: List[Dict[str, Any]],
    preflight: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    status = str(llm_result.get("status") or "none").lower()
    reason = str(llm_result.get("reason") or "").strip()
    missing = [str(x) for x in (llm_result.get("missing") or []) if x]
    slots = llm_result.get("slots") if isinstance(llm_result.get("slots"), dict) else {}

    if status == "none":
        return _drawing_out_with_user_reason(
            {
                "status": "none",
                "review_area": "drawing_area",
                "missing": missing,
            },
            dim_type=dim_type,
            missing=missing,
            llm_reason=reason,
        )

    param_id = str(slots.get("param_id") or "").strip()
    op_id = _normalize_subtype_enum_operator(str(slots.get("operator") or "").strip())
    raw_value = slots.get("value")

    level1_param, implied_value = _resolve_subtype_enum_field(
        dim_type, param_id, preflight=preflight
    )
    if level1_param:
        param_id = str(level1_param.get("id") or "")

    if not level1_param:
        missing = list(dict.fromkeys(missing + ["param_id"]))
        status = "partial" if status == "full" else status

    audit_param = level1_param

    if raw_value is None or raw_value == "":
        if implied_value is not None:
            raw_value = implied_value
        else:
            hint = str((preflight or {}).get("subtype_value_hint") or "").strip()
            if hint:
                raw_value = hint

    if not op_id:
        missing = list(dict.fromkeys(missing + ["operator"]))
        status = "partial" if status == "full" else status
    elif audit_param and not _operator_applicable(op_id, str(audit_param.get("type") or "enum"), operators):
        missing = list(dict.fromkeys(missing + ["operator"]))
        status = "partial" if status == "full" else status

    value: Any = None
    value_labels: Optional[List[str]] = None
    if op_id and op_id not in NO_VALUE_OPERATORS:
        if raw_value is None or raw_value == "":
            missing = list(dict.fromkeys(missing + ["value"]))
            status = "partial" if status == "full" else status
        elif audit_param:
            normalized_raw = _normalize_subtype_enum_value(raw_value)
            value, value_labels = _parse_value(normalized_raw, audit_param)

    if missing and status == "full":
        status = "partial"
    if status not in ("full", "partial"):
        status = "partial" if level1_param else "none"

    if status == "none":
        return _drawing_out_with_user_reason(
            {
                "status": "none",
                "review_area": "drawing_area",
                "missing": missing,
            },
            dim_type=dim_type,
            missing=missing,
            llm_reason=reason,
        )

    condition: Optional[Dict[str, Any]] = None
    if level1_param or status == "partial":
        condition = _compose_drawing_condition(
            dim_type=dim_type,
            level1_param=level1_param,
            audit_param=audit_param,
            op_id=op_id,
            operators=operators,
            value=value,
            value_labels=value_labels,
        )

    out: Dict[str, Any] = {
        "status": status,
        "review_area": "drawing_area",
        "parse_engine": "llm",
    }
    if condition:
        out["condition"] = condition
    if missing:
        out["missing"] = missing
    return _drawing_out_with_user_reason(
        out, dim_type=dim_type, missing=missing, llm_reason=reason
    )


def validate_and_build_drawing_condition(
    llm_result: Dict[str, Any],
    *,
    dim_type: Dict[str, Any],
    operators: List[Dict[str, Any]],
    preflight: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """将 LLM JSON 转为 API 响应（含 condition）。"""
    status = str(llm_result.get("status") or "none").lower()
    reason = str(llm_result.get("reason") or "").strip()
    missing = [str(x) for x in (llm_result.get("missing") or []) if x]
    slots = llm_result.get("slots") if isinstance(llm_result.get("slots"), dict) else {}

    dim_id = str(slots.get("dimension_type_id") or (preflight or {}).get("dimension_type_id") or "").strip()
    expected_id = str(dim_type.get("id") or "")
    if dim_id and expected_id and dim_id != expected_id:
        expected_label = str(dim_type.get("label_zh") or expected_id)
        fallback = f"尺寸类别与所选目标类型不一致（应为「{expected_label}」）"
        return _drawing_out_with_user_reason(
            {
                "status": "none",
                "review_area": "drawing_area",
                "missing": missing,
            },
            dim_type=dim_type,
            missing=missing,
            llm_reason=sanitize_llm_reason_zh(reason) or fallback,
        )

    if status == "none":
        return _drawing_out_with_user_reason(
            {
                "status": "none",
                "review_area": "drawing_area",
                "missing": missing,
            },
            dim_type=dim_type,
            missing=missing,
            llm_reason=reason,
        )

    parse_mode = str((preflight or {}).get("parse_mode") or "").strip()
    if parse_mode == "subtype_enum":
        return _validate_subtype_enum(
            llm_result,
            dim_type=dim_type,
            operators=operators,
            preflight=preflight,
        )

    param_id = str(slots.get("param_id") or "").strip()
    audit_item_id = str(slots.get("audit_item_id") or "").strip()
    op_id = str(slots.get("operator") or "").strip()
    raw_value = slots.get("value")

    level1_param = _find_param_by_id(dim_type, param_id)
    if not level1_param and preflight:
        hint = str(preflight.get("enum_context_hint") or "").strip()
        if hint:
            level1_param = _resolve_enum_value_hint(dim_type, hint)
            if level1_param:
                param_id = str(level1_param.get("id") or "")

    if not level1_param:
        missing = list(dict.fromkeys(missing + ["param_id"]))
        status = "partial" if status == "full" else status

    audit_param: Optional[Dict[str, Any]] = None
    if level1_param:
        if level1_param.get("kind") == "enum_value":
            audit_param = _find_child_param(level1_param, audit_item_id)
            if not audit_param and not audit_item_id:
                missing = list(dict.fromkeys(missing + ["audit_item_id"]))
                status = "partial" if status == "full" else status
        else:
            audit_param = level1_param
            if audit_item_id and audit_item_id != param_id:
                child = _find_child_param(level1_param, audit_item_id)
                if child:
                    audit_param = child

    if level1_param and not audit_param:
        missing = list(dict.fromkeys(missing + ["audit_item_id"]))
        status = "partial" if status == "full" else status

    if not op_id:
        missing = list(dict.fromkeys(missing + ["operator"]))
        status = "partial" if status == "full" else status
    elif audit_param and not _operator_applicable(op_id, str(audit_param.get("type") or ""), operators):
        missing = list(dict.fromkeys(missing + ["operator"]))
        status = "partial" if status == "full" else status

    value: Any = None
    value_labels: Optional[List[str]] = None
    if op_id and op_id not in NO_VALUE_OPERATORS:
        if raw_value is None or raw_value == "":
            missing = list(dict.fromkeys(missing + ["value"]))
            status = "partial" if status == "full" else status
        elif audit_param:
            value, value_labels = _parse_value(raw_value, audit_param)

    if missing and status == "full":
        status = "partial"
    if status not in ("full", "partial"):
        status = "partial" if level1_param else "none"

    if status == "none":
        return _drawing_out_with_user_reason(
            {
                "status": "none",
                "review_area": "drawing_area",
                "missing": missing,
            },
            dim_type=dim_type,
            missing=missing,
            llm_reason=reason,
        )

    condition: Optional[Dict[str, Any]] = None
    if level1_param or status == "partial":
        condition = _compose_drawing_condition(
            dim_type=dim_type,
            level1_param=level1_param,
            audit_param=audit_param,
            op_id=op_id,
            operators=operators,
            value=value,
            value_labels=value_labels,
        )

    out: Dict[str, Any] = {
        "status": status,
        "review_area": "drawing_area",
        "parse_engine": "llm",
    }
    if condition:
        out["condition"] = condition
    if missing:
        out["missing"] = missing
    return _drawing_out_with_user_reason(
        out, dim_type=dim_type, missing=missing, llm_reason=reason
    )
