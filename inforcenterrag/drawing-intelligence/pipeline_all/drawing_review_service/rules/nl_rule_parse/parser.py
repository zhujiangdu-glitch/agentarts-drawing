# -*- coding: utf-8 -*-
"""将自然语言规则解析为结构化条件（绘图区 / 文本区）。"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

OPERATOR_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("gte", re.compile(r"大于等于|≥")),
    ("lte", re.compile(r"小于等于|≤")),
    ("gt", re.compile(r"大于(?!等于)")),
    ("lt", re.compile(r"小于(?!等于)")),
    ("ne", re.compile(r"不等于|≠")),
    ("eq", re.compile(r"等于")),
    ("contains", re.compile(r"包含(?!不)")),
    ("not_contains", re.compile(r"不包含")),
    ("not_empty", re.compile(r"必须填写|不为空|不得为空")),
    ("empty", re.compile(r"必须为空|为空")),
]

AREA_ALIASES: Dict[str, str] = {
    "标题栏": "title_block",
    "明细栏": "bom",
    "变更栏": "revisions",
    "技术要求": "technical_requirements",
    "绘图区": "drawing_area",
}

AREA_LABELS: Dict[str, str] = {v: k for k, v in AREA_ALIASES.items()}

NO_VALUE_OPERATORS = frozenset({"empty", "not_empty"})


def _normalize_text(text: str) -> str:
    s = re.sub(r"\s+", "", str(text or ""))
    return re.sub(r"[，,。.；;：:]", "，", s).strip()


def _match_operator(text: str) -> Optional[Dict[str, str]]:
    for op_id, pattern in OPERATOR_PATTERNS:
        m = pattern.search(text)
        if not m:
            continue
        label = m.group(0)
        idx = text.index(label)
        return {
            "id": op_id,
            "label": label,
            "before": text[:idx],
            "after": text[idx + len(label) :],
        }
    return None


def _operator_label(op_id: str, label: str, operators: List[Dict[str, Any]]) -> str:
    for op in operators:
        if op.get("id") == op_id:
            return str(op.get("label_zh") or label)
    return label


def _find_dimension_type(label: str, dimension_types: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    normalized = _normalize_text(label)
    for dt in dimension_types:
        dt_label = _normalize_text(dt.get("label_zh") or "")
        if dt_label == normalized:
            return dt
    for dt in dimension_types:
        dt_label = _normalize_text(dt.get("label_zh") or "")
        if dt_label and dt_label in normalized:
            return dt
    return None


def _level1_params(dim_type: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [p for p in (dim_type.get("parameters") or []) if p.get("level") == 1]


def _find_param_by_label(dim_type: Dict[str, Any], label: str) -> Optional[Dict[str, Any]]:
    normalized = _normalize_text(label)
    params = _level1_params(dim_type)
    for p in params:
        if _normalize_text(p.get("label_zh") or "") == normalized:
            return p
    for p in params:
        p_label = _normalize_text(p.get("label_zh") or "")
        if p_label and p_label in normalized:
            return p
    return None


def _find_child_param(param: Dict[str, Any], label: str) -> Optional[Dict[str, Any]]:
    normalized = _normalize_text(label)
    for child in param.get("children") or []:
        c_label = _normalize_text(child.get("label_zh") or "")
        if c_label == normalized or (c_label and c_label in normalized):
            return child
    return None


def _audit_item_payload(param: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": param.get("id"),
        "label_zh": param.get("label_zh"),
        "kind": param.get("kind"),
        "level": param.get("level"),
        "type": param.get("type"),
    }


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


def _parse_value(raw_after: str, audit_param: Dict[str, Any]) -> Tuple[Any, Optional[List[str]]]:
    after = re.sub(r"^[，,\s]+", "", raw_after or "").strip()
    if not after:
        return None, None
    if "、" in after:
        parts = [p.strip() for p in after.split("、") if p.strip()]
        if audit_param.get("type") == "enum":
            values, labels = _resolve_enum_values(audit_param, parts)
            return values, labels
        return parts, parts
    try:
        if "." in after:
            num = float(after)
            return num, None
        num = int(after)
        return num, None
    except ValueError:
        if audit_param.get("type") == "enum":
            values, labels = _resolve_enum_values(audit_param, [after])
            return values[0] if len(values) == 1 else values, labels
        return after, None


def _build_drawing_condition(
    dim_type: Dict[str, Any],
    audit_param: Dict[str, Any],
    *,
    annotation_type: Optional[Dict[str, Any]],
    enum_parent: Optional[Dict[str, Any]],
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

    if annotation_type and enum_parent and audit_param.get("id") != annotation_type.get("id"):
        condition["annotationType"] = {
            "id": enum_parent.get("id"),
            "label_zh": annotation_type.get("label_zh") or enum_parent.get("label_zh"),
            "value": enum_parent.get("value"),
        }
        condition["auditItem"] = _audit_item_payload(audit_param)
    elif audit_param.get("kind") == "enum_value":
        condition["annotationType"] = {
            "id": audit_param.get("id"),
            "label_zh": audit_param.get("label_zh"),
            "value": audit_param.get("value"),
        }
        children = audit_param.get("children") or []
        if children:
            condition["auditItem"] = _audit_item_payload(children[0])
    else:
        condition["auditItem"] = _audit_item_payload(audit_param)

    if value is not None:
        condition["value"] = value
        if value_labels:
            condition["valueLabels"] = value_labels
    return condition


def _parse_drawing_rule(
    text: str,
    dimension_types: List[Dict[str, Any]],
    operators: List[Dict[str, Any]],
) -> Dict[str, Any]:
    raw = text.strip()
    if not raw:
        return {"status": "none", "reason": "请输入自然语言规则"}

    area_match = re.match(r"绘图区(?:的)?(.+?)，(.+)", raw)
    if not area_match:
        return {"status": "none", "reason": "未识别为绘图区规则格式"}

    dim_label = area_match.group(1).strip()
    clause = area_match.group(2).strip()

    dim_type = _find_dimension_type(dim_label, dimension_types)
    if not dim_type:
        return {
            "status": "partial",
            "review_area": "drawing_area",
            "reason": f"已识别绘图区，但未匹配尺寸类别「{dim_label}」",
            "partial": {"dimensionType": None, "dimensionLabel": dim_label},
            "missing": ["dimensionType"],
        }

    annotation_type: Optional[Dict[str, Any]] = None
    audit_param: Optional[Dict[str, Any]] = None
    enum_parent: Optional[Dict[str, Any]] = None

    anno_match = re.match(r"标注类型为(.+?)时，(.+)", clause)
    if anno_match:
        anno_label = anno_match.group(1).strip()
        clause = anno_match.group(2).strip()
        enum_parent = next((p for p in _level1_params(dim_type) if p.get("kind") == "enum_value"), None)
        if enum_parent:
            annotation_type = _find_child_param(enum_parent, anno_label) or {
                "id": enum_parent.get("id"),
                "label_zh": anno_label,
                "value": enum_parent.get("value"),
            }

    op_match = _match_operator(clause)
    if not op_match:
        return {
            "status": "partial",
            "review_area": "drawing_area",
            "reason": "已识别尺寸类别，但未识别运算符",
            "partial": {
                "dimensionType": dim_type.get("id"),
                "dimensionLabel": dim_type.get("label_zh"),
                "annotationType": annotation_type,
            },
            "missing": ["operator", "value"],
        }

    if audit_param is None:
        param_label = re.sub(r"[，,]$", "", op_match["before"]).strip()
        audit_param = _find_param_by_label(dim_type, param_label)

    if audit_param is None and annotation_type and enum_parent:
        children = enum_parent.get("children") or []
        audit_param = children[0] if children else None

    if audit_param is None:
        return {
            "status": "partial",
            "review_area": "drawing_area",
            "reason": f"已识别运算符，但未匹配审核项「{op_match['before']}」",
            "partial": {
                "dimensionType": dim_type.get("id"),
                "dimensionLabel": dim_type.get("label_zh"),
                "annotationType": annotation_type,
                "operator": op_match["id"],
            },
            "missing": ["auditItem", "value"],
        }

    active_param = audit_param
    if annotation_type and enum_parent and audit_param.get("kind") != "enum_value":
        child = _find_child_param(enum_parent, annotation_type.get("label_zh") or "")
        if child:
            active_param = child

    op_id = op_match["id"]
    op_label = _operator_label(op_id, op_match["label"], operators)

    value: Any = None
    value_labels: Optional[List[str]] = None
    if op_id not in NO_VALUE_OPERATORS:
        if not op_match["after"].strip():
            return {
                "status": "partial",
                "review_area": "drawing_area",
                "reason": "已识别运算符，缺少条件值",
                "partial": {
                    "dimensionType": dim_type.get("id"),
                    "annotationType": annotation_type,
                    "auditItem": None if audit_param.get("kind") == "enum_value" else audit_param.get("id"),
                    "level2": audit_param.get("id") if audit_param.get("kind") == "enum_value" else None,
                    "operator": op_id,
                },
                "missing": ["value"],
            }
        value, value_labels = _parse_value(op_match["after"], active_param)

    condition = _build_drawing_condition(
        dim_type,
        active_param,
        annotation_type=annotation_type,
        enum_parent=enum_parent,
        op_id=op_id,
        op_label=op_label,
        value=value,
        value_labels=value_labels,
    )

    return {
        "status": "full",
        "review_area": "drawing_area",
        "reason": "已成功解析为结构化绘图区规则",
        "condition": condition,
    }


def _parse_text_existence(text: str, area_id: str) -> Optional[Dict[str, Any]]:
    raw = text.strip()
    area_label = AREA_LABELS.get(area_id, "")
    area_exist = bool(re.search(r"必须包含|必须有|都有", raw)) or (
        bool(re.search(r"必须填写|不得为空|不为空", raw))
        and bool(re.search(r"首页|每页", raw))
        and not re.search(rf"{re.escape(area_label)}\s*[-—]\s*.+?必须填写", raw)
    )
    field_fill = bool(re.search(r"必须填写|不得为空|不为空", raw))

    if area_exist and "首页" in raw and area_label and area_label in raw:
        return {
            "status": "full",
            "review_area": area_id,
            "reason": "已解析为区域存在性检查（首页）",
            "textCondition": {
                "schema_version": 1,
                "condition_kind": "area_existence",
                "rule_category_group": "area_existence",
                "existence_target": "first_page_table",
                "target_label": f"首页 - {area_label}",
                "assertion": "must_exist",
                "operator": {"id": "exists", "label_zh": f"必须包含{area_label}"},
            },
        }

    if area_exist and "每页" in raw and area_label and area_label in raw:
        return {
            "status": "full",
            "review_area": area_id,
            "reason": "已解析为区域存在性检查（每页）",
            "textCondition": {
                "schema_version": 1,
                "condition_kind": "area_existence",
                "rule_category_group": "area_existence",
                "existence_target": "every_page_table",
                "target_label": f"每页 - {area_label}",
                "assertion": "must_exist",
                "operator": {"id": "exists", "label_zh": f"必须包含{area_label}"},
            },
        }

    if not field_fill:
        return None

    field_match = re.search(rf"{re.escape(area_label)}\s*[-—]\s*(.+?)必须填写", raw)
    if field_match:
        field = field_match.group(1).strip()
        return {
            "status": "full",
            "review_area": area_id,
            "reason": "已解析为字段必填性检查",
            "textCondition": {
                "schema_version": 1,
                "condition_kind": "field_required",
                "rule_category_group": "field_required",
                "existence_target": "field_required",
                "property": field,
                "target_label": f"{area_label} - {field}",
                "assertion": "must_fill",
                "operator": {"id": "not_empty", "label_zh": "必须填写"},
            },
        }
    return None


def _parse_text_content(text: str, area_id: str) -> Optional[Dict[str, Any]]:
    m = re.search(r"[（(]([^）)]+)[）)]中的[（(]([^）)]+)[）)]([^（(]+)[（(]([^）)]+)[）)]", text)
    if not m:
        return None
    area_label = m.group(1).strip()
    expected_area = AREA_ALIASES.get(area_label)
    if expected_area and area_id and expected_area != area_id:
        return None

    op_match = _match_operator(m.group(3))
    if not op_match:
        return None

    resolved_area = area_id or expected_area or ""
    return {
        "status": "full",
        "review_area": resolved_area,
        "reason": "已解析为文本内容检查",
        "textCondition": {
            "schema_version": 1,
            "condition_kind": "content",
            "rule_category_group": "content",
            "property": m.group(2).strip(),
            "operator": {"id": op_match["id"], "label_zh": op_match["label"]},
            "value": m.group(4).strip(),
        },
    }


TEXT_REVIEW_AREAS = frozenset({"title_block", "bom", "revisions", "additional_block"})


def parse_natural_language(
    text: str,
    *,
    review_area: str = "",
    dimension_types: Optional[List[Dict[str, Any]]] = None,
    operators: Optional[List[Dict[str, Any]]] = None,
    text_schema_doc: Optional[Dict[str, Any]] = None,
    template_config_url: str = "",
    dimension_type_id: Optional[str] = None,
    preflight: Optional[Dict[str, Any]] = None,
    text_audit_grain: str = "area",
    text_audit_property: str = "",
) -> Dict[str, Any]:
    """
    解析自然语言规则。

    review_area 必填；文本区走 LLM；绘图区预检通过后走 LLM 结构化解析（失败时回退正则）。
    绘图区建议传入 dimension_type_id（用户选定的目标类型），避免仅靠文本猜测。
    若传入预检结果 preflight，则跳过重复预检（用于前端分步弹窗）。
    """
    raw = str(text or "").strip()
    if not raw:
        return {"status": "none", "reason": "请输入自然语言规则"}

    area = str(review_area or "").strip()
    if not area:
        return {"status": "none", "reason": "请先选择审查图纸区域"}

    if area in TEXT_REVIEW_AREAS:
        from .text_parser import parse_text_natural_language

        if not text_schema_doc:
            return {"status": "none", "review_area": area, "reason": "文本区 schema 未加载"}
        if not template_config_url:
            return {"status": "none", "review_area": area, "reason": "字段库 URL 未配置"}
        return parse_text_natural_language(
            raw,
            review_area=area,
            text_schema_doc=text_schema_doc,
            template_config_url=template_config_url,
            preflight=preflight,
            text_audit_grain=text_audit_grain,
            text_audit_property=text_audit_property,
        )

    if area == "technical_requirements":
        try:
            from drawing_review_service.rules.rule_model_schema import load_rule_data_model, review_area_enum_items

            hint = ""
            for item in review_area_enum_items(load_rule_data_model()):
                if str(item.get("id") or "") == area:
                    hint = str(item.get("structured_entry_hint_zh") or "").strip()
                    break
        except Exception:
            hint = ""
        reason = hint or "该区域不支持结构化解析，请保留为自然语言规则"
        return {
            "status": "none",
            "review_area": area,
            "reason": reason,
            "preflight": {
                "passed": False,
                "parse_mode": "unsupported",
                "structured_entry": False,
                "nl_only": True,
                "is_rule_like": True,
                "area_consistent": True,
                "reason": reason,
                "suggestions": [reason],
            },
        }

    if area == "drawing_area":
        from .drawing_parser import parse_drawing_natural_language
        from .field_library import area_label_zh
        from .preflight import preflight_failure_response, run_preflight

        dimension_types = dimension_types or []
        operators = operators or []
        preferred_dim = str(dimension_type_id or "").strip() or None
        if not preferred_dim:
            return {
                "status": "none",
                "review_area": area,
                "reason": "请先选择目标类型",
            }

        if isinstance(preflight, dict) and preflight:
            pf = dict(preflight)
        else:
            pf = run_preflight(
                raw,
                area,
                area_label_zh=area_label_zh(area),
                dimension_types=dimension_types,
                preferred_dimension_type_id=preferred_dim,
            )
        if not pf.get("passed"):
            return preflight_failure_response(pf, area)

        result = parse_drawing_natural_language(
            raw,
            dimension_types=dimension_types,
            operators=operators,
            preflight=pf,
        )
        result["preflight"] = pf
        if not result.get("review_area"):
            result["review_area"] = area
        return result

    return {"status": "none", "reason": f"未知审查区域: {area}"}
