# -*- coding: utf-8 -*-
"""将 DI 结构化规则展开为 audit 引擎可用的扁平条件列表。"""

from __future__ import annotations

from typing import Any, Dict, List

RULE_CATEGORY_STRUCTURED = "structured"
TEXT_REVIEW_AREAS = frozenset({"title_block", "bom", "revisions"})
DRAWING_REVIEW_AREA = "drawing_area"


def _as_dict(obj: Any) -> Dict[str, Any]:
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "to_dict"):
        return dict(obj.to_dict())
    return {}


def rule_to_dict(rule: Any) -> Dict[str, Any]:
    """NaturalLanguageRule / StructuredRule / dict → 统一 dict。"""
    d = _as_dict(rule)
    if not d:
        return {}
    # DI StructuredRule 用顶层 conditions；OCR 用 payload.conditions
    if "payload" not in d and d.get("conditions") is not None:
        d = dict(d)
        d["payload"] = {"conditions": list(d.get("conditions") or [])}
    if not d.get("id") and d.get("rule_id"):
        d = dict(d)
        d["id"] = d["rule_id"]
    return d


def _review_area(rule: Dict[str, Any]) -> str:
    return str(rule.get("review_area") or "").strip()


def _is_structured(rule: Dict[str, Any]) -> bool:
    cat = str(rule.get("rule_category") or "").strip().lower()
    if cat == RULE_CATEGORY_STRUCTURED or cat == "editor":
        return True
    payload = rule.get("payload") if isinstance(rule.get("payload"), dict) else {}
    if payload.get("conditions"):
        return True
    if rule.get("conditions"):
        return True
    return False


def _parent_meta(rule: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": rule.get("id") or rule.get("rule_id"),
        "name": rule.get("name"),
        "review_area": _review_area(rule),
        "severity": rule.get("severity") or "WARNING",
        "modification_suggestion": rule.get("modification_suggestion") or rule.get("suggestion") or "",
        "rule_category": RULE_CATEGORY_STRUCTURED,
        "text_audit_grain": rule.get("text_audit_grain") or "area",
    }


def _flatten_condition(condition: Dict[str, Any]) -> Dict[str, Any]:
    skip = {"schema_version", "kind", "area"}
    return {k: v for k, v in condition.items() if k not in skip}


def expand_drawing_rule_for_audit(rule: Dict[str, Any]) -> List[Dict[str, Any]]:
    if not _is_structured(rule) or _review_area(rule) != DRAWING_REVIEW_AREA:
        return []
    if rule.get("deleted_at"):
        return []
    payload = rule.get("payload") if isinstance(rule.get("payload"), dict) else {}
    conditions = payload.get("conditions") or rule.get("conditions") or []
    parent = _parent_meta(rule)
    out: List[Dict[str, Any]] = []
    for cond in conditions:
        if not isinstance(cond, dict):
            continue
        if not cond.get("dimensionType"):
            continue
        # 公差配合 / 对称公差模板：不要求 auditItem
        kind = str(cond.get("condition_kind") or "")
        if kind in ("fit_tolerance", "symmetric_tolerance", "asymmetric_tolerance"):
            flat = _flatten_condition(cond)
            flat.update(parent)
            flat["area"] = DRAWING_REVIEW_AREA
            out.append(flat)
            continue
        if not cond.get("auditItem"):
            continue
        flat = _flatten_condition(cond)
        flat.update(parent)
        flat["area"] = DRAWING_REVIEW_AREA
        out.append(flat)
    return out


def expand_text_rule_for_audit(rule: Dict[str, Any]) -> List[Dict[str, Any]]:
    area = _review_area(rule)
    if not _is_structured(rule) or area not in TEXT_REVIEW_AREAS:
        return []
    if rule.get("deleted_at"):
        return []
    payload = rule.get("payload") if isinstance(rule.get("payload"), dict) else {}
    conditions = payload.get("conditions") or rule.get("conditions") or []
    parent = _parent_meta(rule)
    out: List[Dict[str, Any]] = []
    for cond in conditions:
        if not isinstance(cond, dict):
            continue
        if not (cond.get("condition_kind") or cond.get("rule_category_group")):
            continue
        flat = _flatten_condition(cond)
        flat.update(parent)
        # 兼容旧字段：保证 condition_kind
        if not flat.get("condition_kind") and flat.get("rule_category_group"):
            flat["condition_kind"] = flat["rule_category_group"]
        out.append(flat)
    return out


def expand_rules_for_drawing_audit(rules: List[Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for rule in rules or []:
        d = rule_to_dict(rule)
        if d:
            out.extend(expand_drawing_rule_for_audit(d))
    return out


def expand_rules_for_text_audit(rules: List[Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for rule in rules or []:
        d = rule_to_dict(rule)
        if d:
            out.extend(expand_text_rule_for_audit(d))
    return out
