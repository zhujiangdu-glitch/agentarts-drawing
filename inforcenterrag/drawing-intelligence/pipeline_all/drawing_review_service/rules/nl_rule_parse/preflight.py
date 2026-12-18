# -*- coding: utf-8 -*-
"""解析前预检：LLM 语义判断 + 确定性硬规则兜底。"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Set

from .drawing_preflight_prompt import DRAWING_PREFLIGHT_SYSTEM_PROMPT, build_drawing_preflight_user_prompt
from .drawing_schema import (
    build_dimension_type_catalog,
    catalog_by_id,
    guess_dimension_type_from_text,
    guess_enum_context_hint,
    list_subtype_labels,
    resolve_annotation_type_payload,
)
from .llm_client import chat_json
from .text_preflight_prompt import TEXT_PREFLIGHT_SYSTEM_PROMPT, VALID_REVIEW_AREAS, build_text_preflight_user_prompt

AREA_PATTERNS: List[tuple[str, str]] = [
    ("标题栏", "title_block"),
    ("明细栏", "bom"),
    ("变更栏", "revisions"),
    ("技术要求", "technical_requirements"),
    ("绘图区", "drawing_area"),
]

AREA_LABELS: Dict[str, str] = {item["id"]: item["label_zh"] for item in VALID_REVIEW_AREAS}

TEXT_REVIEW_AREAS = frozenset({"title_block", "bom", "revisions", "additional_block"})
DRAWING_REVIEW_AREA = "drawing_area"

VALID_AREA_IDS = frozenset(AREA_LABELS.keys())


def _load_review_area_catalog() -> List[Dict[str, Any]]:
    try:
        from drawing_review_service.rules.rule_model_schema import review_area_enum_items

        items = review_area_enum_items()
        if items:
            return items
    except Exception:
        pass
    return list(VALID_REVIEW_AREAS)


def _area_supports_structured_entry(area_id: str, catalog: Optional[List[Dict[str, Any]]] = None) -> bool:
    aid = str(area_id or "").strip()
    for item in catalog or _load_review_area_catalog():
        if str(item.get("id") or "") == aid:
            if "structured_entry" in item:
                return bool(item.get("structured_entry"))
            return True
    return aid != "technical_requirements"


def _area_structured_entry_hint(area_id: str, catalog: Optional[List[Dict[str, Any]]] = None) -> str:
    aid = str(area_id or "").strip()
    for item in catalog or _load_review_area_catalog():
        if str(item.get("id") or "") == aid:
            return str(item.get("structured_entry_hint_zh") or "").strip()
    return ""


def _apply_nl_only_area_gate(
    result: Dict[str, Any],
    review_area: str,
    *,
    catalog: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    配置 structured_entry=false 的区域：不进入结构化解析，但预检仍保留「是否像规则」结论。
    与绘图区 parse_mode=unsupported 对齐，供前端放行智能理解。
    """
    cat = catalog or _load_review_area_catalog()
    if _area_supports_structured_entry(review_area, cat):
        return result

    out = dict(result)
    out["structured_entry"] = False
    hint = _area_structured_entry_hint(review_area, cat)
    label = AREA_LABELS.get(review_area, review_area)
    for item in cat:
        if str(item.get("id") or "") == review_area and item.get("label_zh"):
            label = str(item.get("label_zh"))
            break

    # 规则/区域本身不成立 → 仍属可修复失败，不按 unsupported 放行
    if not out.get("is_rule_like") or not out.get("area_consistent"):
        out["passed"] = False
        out["structured_entry"] = False
        return out

    # 像规则且区域一致：不能结构化，但对齐 unsupported 门禁
    out["passed"] = False
    out["parse_mode"] = "unsupported"
    out["nl_only"] = True
    out["reason"] = hint or out.get("reason") or f"「{label}」不支持结构化录入，请保留为自然语言规则"
    suggestions = list(out.get("suggestions") or [])
    if hint and hint not in suggestions:
        suggestions = [hint] + [s for s in suggestions if s]
    if not suggestions:
        suggestions = [
            "建议保留为自然语言规则，勿做字段级结构化校验。",
            "若需结构化校验，请确认能否归入标题栏/明细栏等支持结构化的区域字段。",
        ]
    out["suggestions"] = suggestions[:5]
    return out

def _enum_context_field_label(dimension_type_id: str) -> str:
    """enum_context_hint 对用户展示时的字段名。"""
    return {
        "hole": "孔标注类型",
        "geometric_tolerance": "公差类型",
        "center_hole": "中心孔型式",
    }.get(dimension_type_id, "具体类型")


def detect_mentioned_areas(text: str) -> List[str]:
    """从文本中识别明确写出的审查区域（确定性，用于兜底）。"""
    raw = str(text or "")
    found: List[str] = []
    seen: Set[str] = set()
    for label, area_id in AREA_PATTERNS:
        if label in raw and area_id not in seen:
            found.append(area_id)
            seen.add(area_id)
    return found


def hard_area_conflict(text: str, review_area: str) -> tuple[bool, List[str]]:
    """确定性硬冲突检测（明文区域名与所选不一致）。"""
    mentioned = detect_mentioned_areas(text)
    suggestions: List[str] = []
    if not review_area or not mentioned:
        return False, suggestions

    selected = review_area.strip()
    mentioned_set = set(mentioned)

    if len(mentioned_set) == 1 and selected not in mentioned_set:
        primary = mentioned[0]
        suggestions.append(
            f"规则正文明确提到「{AREA_LABELS.get(primary, primary)}」，"
            f"与当前所选「{AREA_LABELS.get(selected, selected)}」不一致。"
        )
        suggestions.append(f"建议将「审查图纸区域」改为「{AREA_LABELS.get(primary, primary)}」。")
        return True, suggestions

    if selected in mentioned_set and len(mentioned_set) > 1:
        others = [AREA_LABELS.get(a, a) for a in mentioned if a != selected]
        suggestions.append(
            f"规则同时提到多个区域（含{'、'.join(others)}），"
            f"单条结构化规则仅适用于「{AREA_LABELS.get(selected, selected)}」。"
        )
        suggestions.append("建议拆成多条规则，或保留为自然语言规则。")
        return True, suggestions

    return False, suggestions


def _base_preflight_fields(
    *,
    passed: bool,
    is_rule_like: bool,
    area_consistent: bool,
    mentioned_areas: List[Dict[str, str]],
    suggestions: List[str],
    reason: str,
    engine: str,
) -> Dict[str, Any]:
    return {
        "passed": passed,
        "is_rule_like": is_rule_like,
        "area_consistent": area_consistent,
        "mentioned_areas": mentioned_areas,
        "suggestions": suggestions,
        "reason": reason,
        "engine": engine,
        "preflight_kind": "text",
    }


def _normalize_llm_preflight(raw: Dict[str, Any], review_area: str) -> Dict[str, Any]:
    is_rule_like = bool(raw.get("is_rule_like"))
    area_consistent = bool(raw.get("area_consistent"))
    grain_consistent = raw.get("grain_consistent")
    if grain_consistent is None:
        grain_ok = True
    else:
        grain_ok = bool(grain_consistent)
    passed = bool(raw.get("passed"))

    detected: List[str] = []
    for item in raw.get("detected_areas") or []:
        area_id = str(item).strip()
        if area_id in VALID_AREA_IDS and area_id not in detected:
            detected.append(area_id)

    suggestions = [str(s).strip() for s in (raw.get("suggestions") or []) if str(s).strip()]
    reason = str(raw.get("reason") or "").strip()

    if passed and (not is_rule_like or not area_consistent or not grain_ok):
        passed = False
        if not reason:
            if not grain_ok:
                reason = "预检未通过：规则与所选审核粒度或限定字段不一致"
            else:
                reason = "预检未通过：输入不像可结构化的单区域规则"

    if passed:
        suggestions = []

    mentioned_meta = [{"id": a, "label_zh": AREA_LABELS.get(a, a)} for a in detected]

    return _base_preflight_fields(
        passed=passed,
        is_rule_like=is_rule_like,
        area_consistent=area_consistent,
        mentioned_areas=mentioned_meta,
        suggestions=suggestions,
        reason=reason or ("预检通过" if passed else "预检未通过"),
        engine="llm",
    )


def _apply_drawing_routing(
    result: Dict[str, Any],
    raw: Dict[str, Any],
    *,
    type_catalog: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """合并绘图区尺寸类别路由字段，并校验 editable 类型。"""
    by_id = catalog_by_id(type_catalog)
    dim_id = str(raw.get("dimension_type_id") or "").strip() or None
    parse_mode = str(raw.get("parse_mode") or "").strip() or None
    enum_hint = str(raw.get("enum_context_hint") or "").strip() or None
    subtype_hint = str(raw.get("subtype_value_hint") or "").strip() or None
    dim_label = str(raw.get("dimension_type_label_zh") or "").strip() or None

    result["preflight_kind"] = "drawing"
    result["dimension_type_id"] = dim_id
    result["dimension_type_label_zh"] = dim_label
    result["parse_mode"] = parse_mode
    result["enum_context_hint"] = enum_hint
    result["subtype_value_hint"] = subtype_hint
    if "dimension_type_consistent" in raw:
        result["dimension_type_consistent"] = bool(raw.get("dimension_type_consistent"))

    if not result.get("passed"):
        return result

    if not dim_id or dim_id not in by_id:
        result["passed"] = False
        result["reason"] = result.get("reason") or "未能识别可结构化的尺寸类别"
        result["suggestions"] = [
            "请明确尺寸类别，例如：半径标注、直径标注、孔标注、形位公差",
            "示例：「绘图区的半径标注，半径 大于 10」",
        ]
        return result

    cat = by_id[dim_id]
    if not cat.get("editable"):
        result["passed"] = False
        result["parse_mode"] = "unsupported"
        result["reason"] = (
            f"「{cat.get('label_zh') or dim_id}」暂不支持在规则编辑器中结构化录入"
        )
        note = str(cat.get("note") or "").strip()
        result["suggestions"] = [note] if note else ["建议保留为自然语言规则"]
        return result

    result["dimension_type_label_zh"] = cat.get("label_zh") or dim_id
    result["parse_mode"] = parse_mode or cat.get("parse_mode") or "simple"
    pm = result["parse_mode"]
    if pm == "subtype_enum":
        result["enum_context_hint"] = None
    elif pm == "enum_context":
        result["subtype_value_hint"] = None
    else:
        result["enum_context_hint"] = None
        result["subtype_value_hint"] = None
    if result["parse_mode"] == "unsupported":
        result["passed"] = False
        result["reason"] = result.get("reason") or "该尺寸类别不支持结构化解析"
        result["suggestions"] = ["建议保留为自然语言规则"]

    return result


def _dimension_type_label_aliases(label_zh: str) -> List[str]:
    """生成用于正文匹配的标签别名（长标签优先）。"""
    label = str(label_zh or "").strip()
    if not label:
        return []
    aliases = [label]
    if label.endswith("标注") and len(label) > 2:
        aliases.append(label[:-2])
    # 去重并按长度降序，避免短词抢先
    uniq: List[str] = []
    seen: Set[str] = set()
    for a in sorted(aliases, key=len, reverse=True):
        if a and a not in seen:
            uniq.append(a)
            seen.add(a)
    return uniq


def hard_dimension_type_conflict(
    text: str,
    preferred_dimension_type_id: str,
    *,
    type_catalog: List[Dict[str, Any]],
    dimension_types: Optional[List[Dict[str, Any]]] = None,
) -> tuple[bool, Optional[str], List[str]]:
    """
    确定性冲突：正文明确指向其它尺寸类别，且未同时命中所选类型标签。
    返回 (冲突?, 正文命中的类型id, suggestions)。
    """
    preferred = str(preferred_dimension_type_id or "").strip()
    if not preferred:
        return False, None, []

    by_id = catalog_by_id(type_catalog)
    preferred_cat = by_id.get(preferred)
    if not preferred_cat:
        return False, None, []

    raw = str(text or "")
    preferred_label = str(preferred_cat.get("label_zh") or "")
    preferred_aliases = _dimension_type_label_aliases(preferred_label)
    if any(a in raw for a in preferred_aliases):
        return False, None, []

    # 先按目录标签/别名匹配；再回退到 guess（含 enum 子类型）
    hits: List[tuple[int, str]] = []
    for item in type_catalog:
        if not item.get("editable"):
            continue
        tid = str(item.get("id") or "")
        if not tid or tid == preferred:
            continue
        for alias in _dimension_type_label_aliases(str(item.get("label_zh") or "")):
            if alias and alias in raw:
                hits.append((len(alias), tid))
                break
    if hits:
        hits.sort(reverse=True)
        guessed = hits[0][1]
    else:
        guessed = guess_dimension_type_from_text(raw, type_catalog, dimension_types)
        if guessed == preferred:
            guessed = None

    if not guessed or guessed == preferred:
        return False, None, []

    other = by_id.get(guessed) or {}
    other_label = str(other.get("label_zh") or guessed)
    suggestions = [
        f"规则正文更像「{other_label}」，与所选目标类型「{preferred_label or preferred}」不一致。",
        f"请将「目标类型」改为「{other_label}」，或改写规则使其明确针对「{preferred_label or preferred}」。",
    ]
    return True, guessed, suggestions


def _repair_drawing_preflight(
    result: Dict[str, Any],
    raw: Dict[str, Any],
    *,
    text: str,
    type_catalog: List[Dict[str, Any]],
    dimension_types: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    用 schema 目录纠正 LLM 预检误判（如把 editable=true 的形位公差说成 unsupported）。
    """
    if result.get("passed"):
        return result
    # 与用户选定目标类型不一致时不做自动修复
    if result.get("dimension_type_consistent") is False:
        return result
    if not result.get("is_rule_like") or not result.get("area_consistent"):
        return result

    by_id = catalog_by_id(type_catalog)
    dim_id = str(raw.get("dimension_type_id") or result.get("dimension_type_id") or "").strip() or None

    if not dim_id:
        dim_id = guess_dimension_type_from_text(text, type_catalog, dimension_types)

    if not dim_id:
        reason = str(raw.get("reason") or result.get("reason") or "")
        for item in type_catalog:
            if not item.get("editable"):
                continue
            tid = str(item.get("id") or "")
            label = str(item.get("label_zh") or "")
            if (tid and tid in reason) or (label and label in reason):
                dim_id = tid
                break

    if not dim_id or dim_id not in by_id:
        return result

    cat = by_id[dim_id]
    if not cat.get("editable"):
        return result

    enum_hint = str(raw.get("enum_context_hint") or result.get("enum_context_hint") or "").strip() or None
    subtype_hint = str(raw.get("subtype_value_hint") or result.get("subtype_value_hint") or "").strip() or None
    parse_mode = str(raw.get("parse_mode") or cat.get("parse_mode") or "simple").strip()
    if parse_mode == "unsupported":
        parse_mode = str(cat.get("parse_mode") or "simple")

    if parse_mode == "enum_context" and not enum_hint and dimension_types:
        enum_hint = guess_enum_context_hint(text, dimension_types, dim_id)
    if parse_mode == "subtype_enum" and not subtype_hint and dimension_types:
        subtype_hint = guess_enum_context_hint(text, dimension_types, dim_id)

    dim_label = str(cat.get("label_zh") or dim_id)
    result["passed"] = True
    result["dimension_type_id"] = dim_id
    result["dimension_type_label_zh"] = dim_label
    result["parse_mode"] = parse_mode
    result["enum_context_hint"] = enum_hint if parse_mode == "enum_context" else None
    result["subtype_value_hint"] = subtype_hint if parse_mode == "subtype_enum" else None
    result["suggestions"] = []
    if parse_mode == "subtype_enum" and subtype_hint:
        ctx_label = _enum_context_field_label(dim_id)
        result["reason"] = f"预检通过：{dim_label}（{ctx_label}：{subtype_hint}）"
    elif parse_mode == "enum_context" and enum_hint:
        ctx_label = _enum_context_field_label(dim_id)
        result["reason"] = f"预检通过：{dim_label}（{ctx_label}：{enum_hint}）"
    else:
        result["reason"] = f"预检通过：{dim_label}"
    return result


def _normalize_drawing_llm_preflight(
    raw: Dict[str, Any],
    *,
    type_catalog: List[Dict[str, Any]],
    text: str = "",
    dimension_types: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    base = _normalize_llm_preflight(raw, DRAWING_REVIEW_AREA)
    routed = _apply_drawing_routing(base, raw, type_catalog=type_catalog)
    return _repair_drawing_preflight(
        routed,
        raw,
        text=text,
        type_catalog=type_catalog,
        dimension_types=dimension_types,
    )


def _fallback_rule_preflight(
    text: str,
    review_area: str,
    *,
    type_catalog: Optional[List[Dict[str, Any]]] = None,
    dimension_types: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """LLM 不可用时的规则兜底（简化版）。"""
    raw = str(text or "").strip()
    if len(raw) < 4:
        return _base_preflight_fields(
            passed=False,
            is_rule_like=False,
            area_consistent=True,
            mentioned_areas=[],
            suggestions=["输入过短，请补充完整的审核要求"],
            reason="输入过短，尚不构成规则描述",
            engine="fallback",
        )

    conflict, suggestions = hard_area_conflict(raw, review_area)
    rule_like = bool(
        re.search(
            r"(必须|不得|应|填写|包含|等于|大于|小于|每页|首页|错误|检查|标注|半径|直径|孔|公差)",
            raw,
        )
    )
    passed = rule_like and not conflict
    mentioned = detect_mentioned_areas(raw)

    result = _base_preflight_fields(
        passed=passed,
        is_rule_like=rule_like,
        area_consistent=not conflict,
        mentioned_areas=[{"id": a, "label_zh": AREA_LABELS.get(a, a)} for a in mentioned],
        suggestions=suggestions if suggestions else ([] if passed else ["请明确检查对象与条件"]),
        reason=suggestions[0] if suggestions else ("预检通过" if passed else "输入不像审核规则"),
        engine="fallback",
    )

    if review_area == DRAWING_REVIEW_AREA and type_catalog and passed:
        guessed = guess_dimension_type_from_text(raw, type_catalog, dimension_types)
        fake_raw = {
            "dimension_type_id": guessed,
            "parse_mode": None,
            "enum_context_hint": None,
            "dimension_type_label_zh": None,
        }
        result = _apply_drawing_routing(result, fake_raw, type_catalog=type_catalog)
        if not guessed and result.get("passed"):
            result["passed"] = False
            result["reason"] = "未能识别尺寸类别（离线兜底）"
            result["suggestions"] = ["请明确尺寸类别，如：半径标注、直径标注"]

    return result


def _run_drawing_preflight_llm(
    text: str,
    *,
    area_label_zh: str,
    type_catalog: List[Dict[str, Any]],
    dimension_types: Optional[List[Dict[str, Any]]] = None,
    preferred_dimension_type_id: Optional[str] = None,
    preferred_annotation_type_label_zh: Optional[str] = None,
    preferred_annotation_type_value: Optional[str] = None,
) -> Dict[str, Any]:
    preferred = str(preferred_dimension_type_id or "").strip() or None
    preferred_label = None
    if preferred:
        preferred_label = (catalog_by_id(type_catalog).get(preferred) or {}).get("label_zh")
    llm_raw = chat_json(
        DRAWING_PREFLIGHT_SYSTEM_PROMPT,
        build_drawing_preflight_user_prompt(
            text=text,
            area_label_zh=area_label_zh,
            dimension_type_catalog=type_catalog,
            preferred_dimension_type_id=preferred,
            preferred_dimension_type_label_zh=preferred_label,
            preferred_annotation_type_label_zh=preferred_annotation_type_label_zh,
            preferred_annotation_type_value=preferred_annotation_type_value,
        ),
        label="preflight_drawing",
        source_text=text,
    )
    return _normalize_drawing_llm_preflight(
        llm_raw,
        type_catalog=type_catalog,
        text=text,
        dimension_types=dimension_types,
    )


def _run_text_preflight_llm(
    text: str,
    review_area: str,
    *,
    area_label_zh: str,
    review_area_catalog: Optional[List[Dict[str, Any]]] = None,
    text_audit_grain: str = "area",
    text_audit_property: str = "",
) -> Dict[str, Any]:
    catalog = review_area_catalog or _load_review_area_catalog()
    llm_raw = chat_json(
        TEXT_PREFLIGHT_SYSTEM_PROMPT,
        build_text_preflight_user_prompt(
            text=text,
            review_area=review_area,
            area_label_zh=area_label_zh,
            review_area_catalog=catalog,
            text_audit_grain=text_audit_grain,
            text_audit_property=text_audit_property,
        ),
        label="preflight",
        source_text=text,
    )
    return _normalize_llm_preflight(llm_raw, review_area)


def run_preflight(
    text: str,
    review_area: str,
    *,
    area_label_zh: str = "",
    dimension_types: Optional[List[Dict[str, Any]]] = None,
    preferred_dimension_type_id: Optional[str] = None,
    preferred_annotation_type: Optional[Dict[str, Any]] = None,
    text_audit_grain: str = "area",
    text_audit_property: str = "",
) -> Dict[str, Any]:
    """LLM 预检入口；硬规则冲突会覆盖 LLM 的 passed=true。"""
    raw = str(text or "").strip()
    label = area_label_zh or AREA_LABELS.get(review_area, review_area)
    is_drawing = review_area == DRAWING_REVIEW_AREA
    type_catalog = build_dimension_type_catalog(dimension_types or []) if is_drawing else []
    preferred_dim = str(preferred_dimension_type_id or "").strip() or None
    preferred_anno = preferred_annotation_type if isinstance(preferred_annotation_type, dict) else None

    from .text_preflight_prompt import normalize_text_audit_context

    norm_grain, norm_prop = normalize_text_audit_context(
        review_area, text_audit_grain, text_audit_property
    )

    if not raw:
        out = _base_preflight_fields(
            passed=False,
            is_rule_like=False,
            area_consistent=False,
            mentioned_areas=[],
            suggestions=["请输入自然语言规则"],
            reason="请输入自然语言规则",
            engine="local",
        )
        if is_drawing:
            out["preflight_kind"] = "drawing"
        return out

    if not review_area:
        out = _base_preflight_fields(
            passed=False,
            is_rule_like=True,
            area_consistent=False,
            mentioned_areas=[],
            suggestions=["请先在表单中选择「审查图纸区域」"],
            reason="未选择审查图纸区域",
            engine="local",
        )
        if is_drawing:
            out["preflight_kind"] = "drawing"
        return out

    conflict, hard_suggestions = hard_area_conflict(raw, review_area)
    if conflict:
        mentioned = detect_mentioned_areas(raw)
        out = _base_preflight_fields(
            passed=False,
            is_rule_like=True,
            area_consistent=False,
            mentioned_areas=[{"id": a, "label_zh": AREA_LABELS.get(a, a)} for a in mentioned],
            suggestions=hard_suggestions,
            reason=hard_suggestions[0] if hard_suggestions else "规则与所选审查区域不一致",
            engine="hard_rule",
        )
        if is_drawing:
            out["preflight_kind"] = "drawing"
        return out

    if is_drawing and not type_catalog:
        return _base_preflight_fields(
            passed=False,
            is_rule_like=True,
            area_consistent=True,
            mentioned_areas=[{"id": DRAWING_REVIEW_AREA, "label_zh": "绘图区"}],
            suggestions=["绘图区尺寸类别目录未加载"],
            reason="绘图区 schema 未加载，无法预检",
            engine="local",
        ) | {"preflight_kind": "drawing"}

    if is_drawing and preferred_dim:
        by_id = catalog_by_id(type_catalog)
        if preferred_dim not in by_id:
            return _base_preflight_fields(
                passed=False,
                is_rule_like=True,
                area_consistent=True,
                mentioned_areas=[{"id": DRAWING_REVIEW_AREA, "label_zh": "绘图区"}],
                suggestions=["请重新选择有效的目标类型"],
                reason=f"无效目标类型: {preferred_dim}",
                engine="local",
            ) | {
                "preflight_kind": "drawing",
                "dimension_type_id": preferred_dim,
            }

    area_catalog = None if is_drawing else _load_review_area_catalog()

    preferred_anno_label = None
    preferred_anno_value = None
    if is_drawing and preferred_dim and preferred_anno:
        normalized_preferred = resolve_annotation_type_payload(
            dimension_types or [], preferred_dim, preferred_anno
        )
        if normalized_preferred:
            preferred_anno = normalized_preferred
            preferred_anno_label = str(normalized_preferred.get("label_zh") or "")
            preferred_anno_value = str(normalized_preferred.get("value") or "")
        else:
            preferred_anno = None

    try:
        if is_drawing:
            result = _run_drawing_preflight_llm(
                raw,
                area_label_zh=label,
                type_catalog=type_catalog,
                dimension_types=dimension_types,
                preferred_dimension_type_id=preferred_dim,
                preferred_annotation_type_label_zh=preferred_anno_label,
                preferred_annotation_type_value=preferred_anno_value,
            )
        else:
            result = _run_text_preflight_llm(
                raw,
                review_area,
                area_label_zh=label,
                review_area_catalog=area_catalog,
                text_audit_grain=norm_grain,
                text_audit_property=norm_prop,
            )
    except (RuntimeError, ValueError, OSError) as e:
        result = _fallback_rule_preflight(
            raw,
            review_area,
            type_catalog=type_catalog if is_drawing else None,
            dimension_types=dimension_types if is_drawing else None,
        )
        result["llm_error"] = str(e)
        result["suggestions"] = [str(e)] + list(result.get("suggestions") or [])

    if is_drawing and preferred_dim:
        result = _apply_preferred_dimension_type_gate(
            result,
            preferred_dim,
            type_catalog=type_catalog,
            text=raw,
            dimension_types=dimension_types,
        )
        result = _apply_preferred_subtype_gate(
            result,
            preferred_anno,
            dimension_type_id=preferred_dim,
            text=raw,
            dimension_types=dimension_types,
        )

    if not is_drawing:
        result = _apply_nl_only_area_gate(result, review_area, catalog=area_catalog)
        result["text_audit_grain"] = norm_grain
        if norm_grain == "item" and norm_prop:
            result["text_audit_property"] = norm_prop

    if result.get("passed"):
        if is_drawing and result.get("dimension_type_id"):
            dim_label = result.get("dimension_type_label_zh") or result["dimension_type_id"]
            subtype_hint = str(result.get("subtype_value_hint") or "").strip()
            enum_hint = str(result.get("enum_context_hint") or "").strip()
            ctx_label = _enum_context_field_label(result["dimension_type_id"])
            if subtype_hint and result.get("parse_mode") == "subtype_enum":
                result["reason"] = (
                    result.get("reason") or f"预检通过：{dim_label}（{ctx_label}：{subtype_hint}）"
                )
            elif enum_hint:
                result["reason"] = (
                    result.get("reason") or f"预检通过：{dim_label}（{ctx_label}：{enum_hint}）"
                )
            else:
                result["reason"] = result.get("reason") or f"预检通过：{dim_label}"
        else:
            result["reason"] = result.get("reason") or "预检通过，开始结构化解析"

    if is_drawing:
        result = _attach_suggested_annotation_type(
            result,
            dimension_types=dimension_types,
            text=raw,
        )

    return result


def hard_subtype_conflict(
    text: str,
    preferred_annotation_type: Dict[str, Any],
    *,
    dimension_type_id: str,
    dimension_types: Optional[List[Dict[str, Any]]] = None,
) -> tuple[bool, Optional[str], List[str]]:
    """
    用户已选子类型时：正文明确指向其它子类型标签则冲突。
    返回 (冲突?, 正文命中的其它子类型标签, suggestions)。
    """
    preferred = resolve_annotation_type_payload(
        dimension_types or [],
        dimension_type_id,
        preferred_annotation_type,
    )
    if not preferred:
        return False, None, []
    preferred_label = str(preferred.get("label_zh") or preferred.get("value") or "").strip()
    raw = str(text or "")
    if preferred_label and preferred_label in raw:
        return False, None, []

    labels = list_subtype_labels(dimension_types or [], dimension_type_id)
    other_hits = [lb for lb in labels if lb != preferred_label and lb in raw]
    if not other_hits:
        return False, None, []
    other = other_hits[0]
    ctx = _enum_context_field_label(dimension_type_id)
    suggestions = [
        f"规则正文提到「{other}」，与所选{ctx}「{preferred_label}」不一致。",
        f"请将「{ctx}」改为「{other}」，或改写规则使其明确针对「{preferred_label}」。",
    ]
    return True, other, suggestions


def _apply_preferred_subtype_gate(
    result: Dict[str, Any],
    preferred_annotation_type: Optional[Dict[str, Any]],
    *,
    dimension_type_id: str,
    text: str,
    dimension_types: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """用户已选子类型：冲突则预检失败；一致则固定 hint。"""
    preferred = resolve_annotation_type_payload(
        dimension_types or [],
        dimension_type_id,
        preferred_annotation_type,
    )
    if not preferred:
        return result

    out = dict(result)
    out["preferred_annotation_type"] = preferred
    label = str(preferred.get("label_zh") or preferred.get("value") or "")
    ctx = _enum_context_field_label(dimension_type_id)

    if not out.get("is_rule_like") or not out.get("area_consistent"):
        return out
    if out.get("dimension_type_consistent") is False:
        return out

    hard_conflict, other_label, hard_suggestions = hard_subtype_conflict(
        text,
        preferred,
        dimension_type_id=dimension_type_id,
        dimension_types=dimension_types,
    )
    if hard_conflict:
        out["passed"] = False
        out["subtype_consistent"] = False
        out["detected_subtype_label_zh"] = other_label
        out["suggestions"] = hard_suggestions
        out["reason"] = hard_suggestions[0] if hard_suggestions else f"子类型与所选「{label}」不一致"
        return out

    out["subtype_consistent"] = True
    out["suggested_annotation_type"] = preferred
    # 与结构化 parse hint 对齐，便于后续解析 / UI 展示
    pm = str(out.get("parse_mode") or "").strip()
    if pm == "subtype_enum":
        out["subtype_value_hint"] = label
        out["enum_context_hint"] = None
    elif pm == "enum_context":
        out["enum_context_hint"] = label
    else:
        # 用户显式选了子类型：即便 LLM 判 simple，也带上 hint 供 NL 落库
        out["enum_context_hint"] = out.get("enum_context_hint") or label
    if out.get("passed"):
        out["reason"] = out.get("reason") or f"预检通过：{out.get('dimension_type_label_zh') or dimension_type_id}（{ctx}：{label}）"
        out["suggestions"] = []
    return out


def _attach_suggested_annotation_type(
    result: Dict[str, Any],
    *,
    dimension_types: Optional[List[Dict[str, Any]]] = None,
    text: str = "",
) -> Dict[str, Any]:
    """预检通过后，把猜到的子类型规范为 suggested_annotation_type（供前端未选时自动填入）。"""
    out = dict(result)
    if out.get("suggested_annotation_type"):
        return out
    if out.get("passed") is False:
        return out
    dim_id = str(out.get("dimension_type_id") or "").strip()
    if not dim_id:
        return out
    hint = (
        str(out.get("subtype_value_hint") or "").strip()
        or str(out.get("enum_context_hint") or "").strip()
    )
    # LLM 未给 hint（如 parse_mode=simple）时，从正文硬匹配子类型标签
    if not hint and text:
        hint = guess_enum_context_hint(text, dimension_types or [], dim_id) or ""
    if not hint:
        return out
    payload = resolve_annotation_type_payload(dimension_types or [], dim_id, hint)
    if payload:
        out["suggested_annotation_type"] = payload
    return out


def _apply_preferred_dimension_type_gate(
    result: Dict[str, Any],
    preferred_dim: str,
    *,
    type_catalog: List[Dict[str, Any]],
    text: str = "",
    dimension_types: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    用户已选定目标类型时：校验正文与所选类型一致；不一致则预检失败。
    一致时固定使用用户选定的 dimension_type_id。
    """
    by_id = catalog_by_id(type_catalog)
    cat = by_id.get(preferred_dim)
    if not cat:
        return result

    result = dict(result)
    preferred_label = str(cat.get("label_zh") or preferred_dim)
    detected_id = str(result.get("dimension_type_id") or "").strip() or None
    detected_label = str(result.get("dimension_type_label_zh") or "").strip() or None
    if detected_id and detected_id in by_id:
        detected_label = str(by_id[detected_id].get("label_zh") or detected_id)

    result["preflight_kind"] = "drawing"
    result["preferred_dimension_type_id"] = preferred_dim
    result["detected_dimension_type_id"] = detected_id

    if not result.get("is_rule_like") or not result.get("area_consistent"):
        result["dimension_type_id"] = preferred_dim
        result["dimension_type_label_zh"] = preferred_label
        return result

    if not cat.get("editable"):
        result["passed"] = False
        result["dimension_type_id"] = preferred_dim
        result["dimension_type_label_zh"] = preferred_label
        result["dimension_type_consistent"] = False
        result["parse_mode"] = "unsupported"
        result["reason"] = f"「{preferred_label}」暂不支持在规则编辑器中结构化录入"
        note = str(cat.get("note") or "").strip()
        result["suggestions"] = [note] if note else ["建议保留为自然语言规则"]
        return result

    hard_conflict, hard_detected, hard_suggestions = hard_dimension_type_conflict(
        text,
        preferred_dim,
        type_catalog=type_catalog,
        dimension_types=dimension_types,
    )
    llm_consistent = result.get("dimension_type_consistent")
    llm_conflict = llm_consistent is False or (
        detected_id is not None and detected_id != preferred_dim
    )

    # 正文关键词已明确命中所选类型时，覆盖 LLM 误判为其它类型
    preferred_in_text = any(
        a in str(text or "") for a in _dimension_type_label_aliases(preferred_label)
    )
    if preferred_in_text and detected_id and detected_id != preferred_dim:
        llm_conflict = False

    if hard_conflict or (llm_conflict and not preferred_in_text):
        conflict_id = hard_detected or (detected_id if detected_id != preferred_dim else None)
        conflict_label = None
        if conflict_id and conflict_id in by_id:
            conflict_label = str(by_id[conflict_id].get("label_zh") or conflict_id)
        elif detected_label and detected_id != preferred_dim:
            conflict_label = detected_label

        result["passed"] = False
        result["dimension_type_consistent"] = False
        result["dimension_type_id"] = preferred_dim
        result["dimension_type_label_zh"] = preferred_label
        if conflict_id:
            result["detected_dimension_type_id"] = conflict_id
        if hard_suggestions:
            result["suggestions"] = hard_suggestions
            result["reason"] = hard_suggestions[0]
        else:
            if conflict_label:
                result["reason"] = (
                    f"规则正文更像「{conflict_label}」，与所选目标类型「{preferred_label}」不一致"
                )
                result["suggestions"] = [
                    f"请将「目标类型」改为「{conflict_label}」，或改写规则使其明确针对「{preferred_label}」。",
                ]
            else:
                result["reason"] = (
                    result.get("reason")
                    or f"规则正文与所选目标类型「{preferred_label}」不一致"
                )
                result["suggestions"] = list(result.get("suggestions") or []) or [
                    f"请确认规则针对「{preferred_label}」，或改选正确的目标类型。",
                ]
        return result

    # 一致：固定为用户选定类型，并允许进入后续解析
    result["dimension_type_id"] = preferred_dim
    result["dimension_type_label_zh"] = preferred_label
    result["dimension_type_consistent"] = True
    result["parse_mode"] = result.get("parse_mode") or cat.get("parse_mode") or "simple"
    if result["parse_mode"] == "unsupported":
        result["parse_mode"] = cat.get("parse_mode") or "simple"
    result["passed"] = True
    if not result.get("reason") or detected_id != preferred_dim:
        result["reason"] = f"预检通过：{preferred_label}"
    result["suggestions"] = []
    return result


def preflight_failure_response(preflight: Dict[str, Any], review_area: str) -> Dict[str, Any]:
    """预检未通过时的 API 响应体。"""
    return {
        "status": "none",
        "review_area": review_area,
        "reason": preflight.get("reason") or "预检未通过",
        "preflight": preflight,
    }
