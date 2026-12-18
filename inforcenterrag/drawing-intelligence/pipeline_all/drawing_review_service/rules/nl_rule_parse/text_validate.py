# -*- coding: utf-8 -*-
"""校验 LLM 输出并组装 textCondition。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from .field_library import area_label_zh
from .text_nl_format import SEGMENT_ATTRIBUTE, format_text_condition_nl
from .text_preflight_prompt import normalize_text_audit_context
from .user_facing import attach_missing_labels_zh, missing_keys_to_labels_zh, sanitize_llm_reason_zh

TEXT_KINDS = frozenset({"area_existence", "field_required", "content", "format", "existence"})
AREA_EXISTENCE_TARGETS = frozenset({"first_page_table", "every_page_table"})
FIELD_EXISTENCE_TARGETS = frozenset({"field_required"})
EXISTENCE_TARGETS = AREA_EXISTENCE_TARGETS | FIELD_EXISTENCE_TARGETS
CONTENT_OPS = frozenset({"eq", "ne", "contains", "not_contains"})
FORMAT_EQ_OPS = frozenset({"eq", "ne"})
FORMAT_CONTAINS_OPS = frozenset({"contains", "not_contains"})
FORMAT_ATTRS = frozenset({"char_type", "font", "font_size", "color", "decimal_places", SEGMENT_ATTRIBUTE})


def _normalize_kind(kind: str, target: str = "") -> str:
    """将旧 existence 归一到 area_existence / field_required。"""
    k = str(kind or "").strip()
    t = str(target or "").strip()
    if k == "existence":
        if t in FIELD_EXISTENCE_TARGETS:
            return "field_required"
        if t in AREA_EXISTENCE_TARGETS:
            return "area_existence"
        return "existence"
    return k


def _match_field(property_name: str, field_names: List[str]) -> Optional[str]:
    """将 LLM 给出的字段名映射到字段库；无法映射时返回 None（不保留库外名称）。"""
    raw = str(property_name or "").strip()
    if not raw or not field_names:
        return None
    if raw in field_names:
        return raw
    matches: List[tuple[int, str]] = []
    for name in field_names:
        if name in raw or raw in name:
            matches.append((len(name), name))
    if not matches:
        return None
    matches.sort(reverse=True)
    return matches[0][1]


def _note_missing_property(
    *,
    raw_prop: str,
    missing: List[str],
    reason: str,
    status: str,
) -> tuple[List[str], str, str]:
    missing = list(dict.fromkeys(missing + ["property"]))
    status = "partial" if status == "full" else status
    if raw_prop and not reason:
        reason = f"字段「{raw_prop}」不在可选字段列表中，请手动选择字段"
    return missing, reason, status


def _op_meta(op_id: str, operators: List[Dict[str, Any]]) -> Dict[str, str]:
    for op in operators:
        if op.get("id") == op_id:
            return {"id": op_id, "label_zh": str(op.get("label_zh") or op_id)}
    return {"id": op_id, "label_zh": op_id}


def _label_map(options: List[Dict[str, Any]]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for opt in options or []:
        val = str(opt.get("value") if opt.get("value") is not None else "")
        out[val] = str(opt.get("label_zh") or val)
    return out


def _resolve_enum_value(raw: Any, options: List[Dict[str, Any]]) -> Optional[str]:
    if raw is None:
        return None
    text = str(raw).strip()
    for opt in options or []:
        if str(opt.get("value")) == text or str(opt.get("label_zh")) == text:
            return str(opt.get("value"))
    return text or None


def _resolve_enum_list(raw: Any, options: List[Dict[str, Any]]) -> List[str]:
    if raw is None:
        return []
    items = raw if isinstance(raw, list) else [raw]
    resolved: List[str] = []
    for item in items:
        val = _resolve_enum_value(item, options)
        if val:
            resolved.append(val)
    return resolved


def _attribute_label_zh(attribute_id: str, schema_excerpt: Dict[str, Any]) -> str:
    aid = str(attribute_id or "").strip()
    if not aid:
        return ""
    for group in schema_excerpt.get("format_attributes") or []:
        for item in group.get("items") or []:
            if str(item.get("id") or "") == aid:
                return str(item.get("label_zh") or aid)
    fallback = {
        "char_type": "字符类型",
        "font": "字体",
        "font_size": "字高",
        "color": "颜色",
        "decimal_places": "小数位数",
        SEGMENT_ATTRIBUTE: "分段格式",
    }
    return fallback.get(aid, aid)


def _slot_property_with_form_hint(
    raw_prop: str,
    *,
    review_area: str,
    text_audit_grain: str,
    text_audit_property: str,
    field_names: List[str],
) -> str:
    prop = str(raw_prop or "").strip()
    grain, form_prop = normalize_text_audit_context(
        review_area, text_audit_grain, text_audit_property
    )
    if grain != "item" or not form_prop or form_prop == "__all__":
        return prop
    hinted = _match_field(form_prop, field_names)
    if not prop and hinted:
        return hinted
    return prop


def _existence_target_label(review_area: str, target: str, prop: str) -> str:
    area = area_label_zh(review_area)
    if target == "first_page_table":
        return f"首页 - {area}"
    if target == "every_page_table":
        return f"每页 - {area}"
    if target == "field_required" and prop:
        return f"{area} - {prop}"
    return target


def validate_and_build_text_condition(
    llm_result: Dict[str, Any],
    *,
    review_area: str,
    field_names: List[str],
    schema_excerpt: Dict[str, Any],
    text_audit_grain: str = "area",
    text_audit_property: str = "",
) -> Dict[str, Any]:
    """将 LLM JSON 转为 API 响应（含 textCondition）。"""
    status = str(llm_result.get("status") or "none").lower()
    reason = str(llm_result.get("reason") or "").strip()
    missing = [str(x) for x in (llm_result.get("missing") or []) if x]
    raw_kind = llm_result.get("condition_kind")
    slots = llm_result.get("slots") if isinstance(llm_result.get("slots"), dict) else {}
    target_hint = str(slots.get("existence_target") or "").strip()
    kind = _normalize_kind(str(raw_kind or ""), target_hint)

    norm_grain, norm_prop = normalize_text_audit_context(
        review_area, text_audit_grain, text_audit_property
    )

    if status == "none" or not kind:
        return attach_missing_labels_zh(
            {
                "status": "none",
                "review_area": review_area,
                "reason": reason or "无法解析为文本区结构化规则，请保留为自然语言规则",
                "missing": missing,
                "text_audit_grain": norm_grain,
            }
        )

    if kind not in TEXT_KINDS or kind == "existence":
        # existence 未带可识别 target 时无法归一
        if kind == "existence":
            return attach_missing_labels_zh(
                {
                    "status": "none",
                    "review_area": review_area,
                    "reason": reason or "存在性规则缺少存在性范围（首页/每页/字段）",
                    "missing": list(dict.fromkeys(missing + ["existence_target"])),
                    "text_audit_grain": norm_grain,
                }
            )
        return attach_missing_labels_zh(
            {
                "status": "none",
                "review_area": review_area,
                "reason": reason or f"无法识别的规则类型：{kind}",
                "missing": missing,
                "text_audit_grain": norm_grain,
            }
        )

    content_ops = list(schema_excerpt.get("content_operators") or [])
    char_opts = list(schema_excerpt.get("char_type_options") or [])
    font_opts = list(schema_excerpt.get("font_options") or [])
    color_opts = list(schema_excerpt.get("color_options") or [])
    sep_opts = list(schema_excerpt.get("separator_options") or [])

    condition: Dict[str, Any] = {
        "schema_version": 1,
        "condition_kind": kind,
        "rule_category_group": kind,
    }

    if kind == "area_existence":
        target = target_hint or str(slots.get("existence_target") or "").strip()
        if target not in AREA_EXISTENCE_TARGETS:
            missing = list(dict.fromkeys(missing + ["existence_target"]))
            status = "partial" if status == "full" else status
        else:
            condition["existence_target"] = target
            condition["target_label"] = _existence_target_label(review_area, target, "")
            condition["assertion"] = "must_exist"
            condition["operator"] = {
                "id": "exists",
                "label_zh": f"必须包含{area_label_zh(review_area)}",
            }

    elif kind == "field_required":
        target = "field_required"
        prop = _slot_property_with_form_hint(
            str(slots.get("property") or "").strip(),
            review_area=review_area,
            text_audit_grain=norm_grain,
            text_audit_property=norm_prop,
            field_names=field_names,
        )
        raw_prop = prop
        matched = _match_field(prop, field_names)
        if not matched:
            missing, reason, status = _note_missing_property(
                raw_prop=raw_prop, missing=missing, reason=reason, status=status
            )
        else:
            prop = matched
            condition["property"] = prop
        condition["existence_target"] = target
        condition["target_label"] = _existence_target_label(review_area, target, prop)
        condition["assertion"] = "must_fill"
        condition["operator"] = {"id": "not_empty", "label_zh": "必须填写"}

    elif kind == "content":
        raw_prop = _slot_property_with_form_hint(
            str(slots.get("property") or "").strip(),
            review_area=review_area,
            text_audit_grain=norm_grain,
            text_audit_property=norm_prop,
            field_names=field_names,
        )
        prop = _match_field(raw_prop, field_names)
        op_id = str(slots.get("operator") or "").strip()
        value = slots.get("value")
        if not prop:
            missing, reason, status = _note_missing_property(
                raw_prop=raw_prop, missing=missing, reason=reason, status=status
            )
        else:
            condition["property"] = prop
            condition["property_label"] = f"{area_label_zh(review_area)} - {prop}"
        if op_id not in CONTENT_OPS:
            missing = list(dict.fromkeys(missing + ["operator"]))
            status = "partial" if status == "full" else status
        else:
            condition["operator"] = _op_meta(op_id, content_ops)
        if value is None or value == "":
            missing = list(dict.fromkeys(missing + ["value"]))
            status = "partial" if status == "full" else status
        else:
            condition["value"] = value

    elif kind == "format":
        raw_prop = _slot_property_with_form_hint(
            str(slots.get("property") or "").strip(),
            review_area=review_area,
            text_audit_grain=norm_grain,
            text_audit_property=norm_prop,
            field_names=field_names,
        )
        prop = _match_field(raw_prop, field_names)
        attribute = str(slots.get("attribute") or "").strip()
        if not prop:
            missing, reason, status = _note_missing_property(
                raw_prop=raw_prop, missing=missing, reason=reason, status=status
            )
        else:
            condition["property"] = prop
            condition["property_label"] = f"{area_label_zh(review_area)} - {prop}"

        if attribute not in FORMAT_ATTRS:
            missing = list(dict.fromkeys(missing + ["attribute"]))
            status = "partial" if status == "full" else status
        else:
            condition["attribute"] = attribute
            condition["attribute_label"] = _attribute_label_zh(attribute, schema_excerpt)

        if attribute == SEGMENT_ATTRIBUTE:
            condition["format_mode"] = "segment"
            segments = slots.get("segments")
            separator = slots.get("separator")
            if not isinstance(segments, list) or not segments:
                missing = list(dict.fromkeys(missing + ["segments"]))
                status = "partial" if status == "full" else status
            else:
                norm_segments: List[Dict[str, Any]] = []
                for seg in segments:
                    if not isinstance(seg, dict):
                        continue
                    norm_segments.append(
                        {
                            "length": int(seg.get("length") or 0),
                            "char_type": str(seg.get("char_type") or ""),
                        }
                    )
                condition["segments"] = norm_segments
                condition["part_count"] = len(norm_segments)
            if separator is None:
                missing = list(dict.fromkeys(missing + ["separator"]))
                status = "partial" if status == "full" else status
            else:
                sep_val = _resolve_enum_value(separator, sep_opts) or str(separator)
                condition["separator"] = sep_val
                condition["separator_label"] = _label_map(sep_opts).get(sep_val, sep_val)
        else:
            op_id = str(slots.get("operator") or "eq").strip()
            allowed = FORMAT_CONTAINS_OPS if attribute == "char_type" else FORMAT_EQ_OPS
            if op_id not in allowed:
                op_id = "contains" if attribute == "char_type" else "eq"
            fmt_ops = (
                list((schema_excerpt.get("format_operator_sets") or {}).get("contains") or [])
                if attribute == "char_type"
                else list((schema_excerpt.get("format_operator_sets") or {}).get("eq") or [])
            )
            condition["operator"] = _op_meta(op_id, fmt_ops or content_ops)
            raw_val = slots.get("value")
            if raw_val is None or raw_val == "":
                missing = list(dict.fromkeys(missing + ["value"]))
                status = "partial" if status == "full" else status
            elif attribute == "char_type":
                resolved = _resolve_enum_list(raw_val, char_opts)
                condition["value"] = resolved
                cmap = _label_map(char_opts)
                condition["value_labels"] = [cmap.get(v, v) for v in resolved]
            elif attribute == "font":
                resolved = _resolve_enum_value(raw_val, font_opts)
                if resolved:
                    condition["value"] = resolved
                    condition["value_label"] = _label_map(font_opts).get(resolved, resolved)
                else:
                    missing = list(dict.fromkeys(missing + ["value"]))
                    status = "partial" if status == "full" else status
            elif attribute == "color":
                resolved = _resolve_enum_value(raw_val, color_opts)
                if resolved:
                    condition["value"] = resolved
                    condition["value_label"] = _label_map(color_opts).get(resolved, resolved)
                else:
                    missing = list(dict.fromkeys(missing + ["value"]))
                    status = "partial" if status == "full" else status
            else:
                condition["value"] = raw_val

    if missing and status == "full":
        status = "partial"
    if status not in ("full", "partial", "none"):
        status = "partial" if condition.get("condition_kind") else "none"

    if status == "none":
        return attach_missing_labels_zh(
            {
                "status": "none",
                "review_area": review_area,
                "reason": reason or "无法解析为文本区结构化规则",
                "missing": missing,
                "text_audit_grain": norm_grain,
            }
        )

    nl_summary = ""
    if condition.get("condition_kind"):
        nl_summary = format_text_condition_nl(
            review_area,
            condition,
            content_operators=content_ops,
        )
        condition["natural_language"] = nl_summary

    user_reason = reason
    if status == "full":
        user_reason = nl_summary or "已成功解析为文本区结构化规则"
    elif status == "partial":
        base = nl_summary or sanitize_llm_reason_zh(reason) or "已部分识别结构化条件"
        missing_zh = missing_keys_to_labels_zh(missing)
        user_reason = (
            f"{base}；待补全：{'、'.join(missing_zh)}" if missing_zh else base or "已部分解析，请补全结构化字段"
        )
    else:
        user_reason = sanitize_llm_reason_zh(reason) or reason or "无法解析为文本区结构化规则"

    out: Dict[str, Any] = {
        "status": status,
        "review_area": review_area,
        "reason": user_reason,
        "textCondition": condition,
        "text_audit_grain": norm_grain,
    }
    if norm_grain == "item" and norm_prop:
        out["text_audit_property"] = norm_prop
    if missing:
        out["missing"] = missing
    return attach_missing_labels_zh(out)
