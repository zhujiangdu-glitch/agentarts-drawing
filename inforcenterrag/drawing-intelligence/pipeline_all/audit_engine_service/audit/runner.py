# -*- coding: utf-8 -*-
"""
审核入口：对「已解析的标注属性」逐条执行持久化规则。

pipeline 中的标注经参数提取后，传入 ``run_audit`` 即可；
demo 里用 manifest 行只是为了解耦调试，不是审核核心概念。
"""

from __future__ import annotations

from typing import Any, Dict, List

from .enum_check import check_enum
from .matcher import audit_item_type, rule_applies, rules_for_dimension
from .numeric_check import check_numeric
from .resolver import resolve_audit_value
from .schema_index import AuditSchemaIndex, get_audit_schema_index
from .text_check import check_text
from .types import AuditResult, failed, skipped

NUMERIC_TYPES = frozenset({"integer", "float", "number"})


def audit_parsed_attribute(
    parsed: Dict[str, Any],
    rules: List[Dict[str, Any]],
    *,
    schema: AuditSchemaIndex | None = None,
) -> List[AuditResult]:
    """
    对单个标注的某一尺寸类型解析结果，执行所有匹配规则。

    Parameters
    ----------
    parsed :
        含 ``attribute_id``、``params``、``parse_ok`` 等字段（参数提取输出）。
    rules :
        ``saved_rules.json`` 中的规则列表。
    """
    dim_id = str(parsed.get("attribute_id") or "")
    params = parsed.get("params") or {}
    parse_ok = bool(parsed.get("parse_ok"))
    schema_index = schema or get_audit_schema_index()
    matched_rules = rules_for_dimension(rules, dim_id)
    results: List[AuditResult] = []

    for rule in matched_rules:
        applies, skip_reason = rule_applies(
            rule,
            dim_id=dim_id,
            params=params,
        )
        if not applies:
            results.append(
                skipped(rule, reason=skip_reason, dimension_type_id=dim_id)
            )
            continue

        if not parse_ok:
            results.append(
                failed(
                    rule,
                    actual_value=None,
                    message="参数解析失败，无法审核",
                    dimension_type_id=dim_id,
                )
            )
            continue

        resolved = resolve_audit_value(rule, params, schema_index)
        if resolved.skipped:
            results.append(
                skipped(rule, reason=resolved.skip_reason, dimension_type_id=dim_id)
            )
            continue

        actual = resolved.value
        param_type = audit_item_type(rule)

        if param_type == "enum":
            results.append(
                check_enum(actual, rule, dimension_type_id=dim_id)
            )
        elif param_type in NUMERIC_TYPES:
            results.append(
                check_numeric(actual, rule, dimension_type_id=dim_id)
            )
        elif param_type == "text":
            results.append(
                check_text(actual, rule, dimension_type_id=dim_id)
            )
        else:
            results.append(
                skipped(
                    rule,
                    reason=f"暂不支持的参数类型: {param_type}",
                    dimension_type_id=dim_id,
                )
            )

    return results


def run_audit(
    parsed_attributes: List[Dict[str, Any]],
    rules: List[Dict[str, Any]],
    *,
    schema: AuditSchemaIndex | None = None,
) -> List[Dict[str, Any]]:
    """
    对一条标注上的全部解析属性执行审核。

    Parameters
    ----------
    parsed_attributes :
        参数提取模块输出列表（每个元素对应一个分类标签）。
    rules :
        持久化规则列表。

    Returns
    -------
    list[dict]
        扁平化的审核结果，每条规则一项；附带 annotation_id / crop_path 便于报告跳转。
    """
    schema_index = schema or get_audit_schema_index()
    out: List[Dict[str, Any]] = []
    for parsed in parsed_attributes:
        for result in audit_parsed_attribute(parsed, rules, schema=schema_index):
            d = result.to_dict()
            ann_id = str(parsed.get("annotation_id") or "")
            if ann_id:
                d["annotation_id"] = ann_id
            crop = str(parsed.get("crop_path") or "")
            if crop:
                d["crop_path"] = crop
            out.append(d)
    return out
