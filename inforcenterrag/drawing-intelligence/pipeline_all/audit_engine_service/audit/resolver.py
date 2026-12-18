# -*- coding: utf-8 -*-
"""按 audit schema 的 maps_to / when 从存储层 params 解析审核取值。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from .matcher import audit_item_id, dimension_type_id
from .schema_index import AuditFieldMapping, AuditSchemaIndex, get_audit_schema_index
from .segment_resolve import (
    HOLE_FEATURE_KIND_FIELD,
    LEGACY_HOLE_MACHINING_TYPE_FIELD,
    hole_has_feature_kind,
    normalize_hole_feature_kind,
    resolve_canonical_value,
)


@dataclass(frozen=True)
class ResolveOutcome:
    """审核参数解析结果。"""

    ok: bool
    value: Any = None
    skipped: bool = False
    skip_reason: str = ""
    canonical_field: str = ""


def _when_matches(when: Dict[str, Any], params: Dict[str, Any]) -> bool:
    if not when:
        return True
    for key, expected in when.items():
        actual = params.get(key)
        if isinstance(expected, bool):
            if bool(actual) != expected:
                return False
        elif actual != expected:
            return False
    return True


def _audit_context_matches(
    audit_context: Dict[str, str],
    params: Dict[str, Any],
) -> bool:
    for key, expected in audit_context.items():
        if key in (HOLE_FEATURE_KIND_FIELD, LEGACY_HOLE_MACHINING_TYPE_FIELD):
            if not hole_has_feature_kind(params, str(expected)):
                return False
        elif params.get(key) != expected:
            return False
    return True


def _filter_mappings_for_rule(
    candidates: List[AuditFieldMapping],
    *,
    params: Dict[str, Any],
    annotation_value: str,
) -> List[AuditFieldMapping]:
    if not candidates:
        return []

    norm_annotation = normalize_hole_feature_kind(annotation_value) if annotation_value else ""

    if norm_annotation:
        by_context = [
            c
            for c in candidates
            if c.audit_context and _audit_context_matches(c.audit_context, params)
        ]
        if by_context:
            return by_context

        by_annotation = [
            c
            for c in candidates
            if c.audit_context
            and any(
                normalize_hole_feature_kind(str(v)) == norm_annotation
                for v in c.audit_context.values()
            )
        ]
        if by_annotation:
            return by_annotation

        direct = [c for c in candidates if not c.audit_context]
        if direct:
            return direct
        return candidates

    contextual = [c for c in candidates if not c.audit_context]
    return contextual or candidates


def _read_mapping_value(
    params: Dict[str, Any],
    mapping: AuditFieldMapping,
) -> Any:
    return resolve_canonical_value(
        params,
        canonical_field=mapping.canonical_field,
        segment_type=mapping.segment_type,
        segment_field=mapping.segment_field,
    )


def resolve_audit_value(
    rule: Dict[str, Any],
    params: Dict[str, Any],
    schema: Optional[AuditSchemaIndex] = None,
) -> ResolveOutcome:
    """
    将规则 auditItem 解析为可比较的存储层数值/枚举值。

    - 存在 maps_to.when 且条件不满足 → skipped
    - 条件满足 → 读取 canonical 字段
    - 无 schema 映射 → 回退 params[auditItem.id]
    """
    dim_id = dimension_type_id(rule)
    audit_id = audit_item_id(rule)
    if not dim_id or not audit_id:
        return ResolveOutcome(ok=False, skipped=True, skip_reason="规则缺少尺寸类型或审核项")

    index = schema or get_audit_schema_index()
    annotation_value = str((rule.get("annotationType") or {}).get("value") or "")
    candidates = _filter_mappings_for_rule(
        index.mappings_for(dim_id, audit_id),
        params=params,
        annotation_value=annotation_value,
    )

    if not candidates:
        legacy_ids = {HOLE_FEATURE_KIND_FIELD, LEGACY_HOLE_MACHINING_TYPE_FIELD}
        if audit_id in legacy_ids:
            return ResolveOutcome(
                ok=True,
                value=resolve_canonical_value(params, canonical_field="feature_kinds"),
                canonical_field="feature_kinds",
            )
        return ResolveOutcome(
            ok=True,
            value=params.get(audit_id),
            canonical_field=audit_id,
        )

    matched: List[AuditFieldMapping] = []
    for mapping in candidates:
        if _when_matches(mapping.when, params):
            matched.append(mapping)

    if not matched:
        item_label = str((rule.get("auditItem") or {}).get("label_zh") or audit_id)
        return ResolveOutcome(
            ok=False,
            skipped=True,
            skip_reason=f"当前标注不满足「{item_label}」的取值条件",
        )

    mapping = matched[0]
    value = _read_mapping_value(params, mapping)
    return ResolveOutcome(
        ok=True,
        value=value,
        canonical_field=mapping.canonical_field,
    )
