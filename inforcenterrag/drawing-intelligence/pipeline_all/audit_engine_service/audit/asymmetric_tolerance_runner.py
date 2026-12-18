# -*- coding: utf-8 -*-
"""绘图区非对称公差结构化审核入口。"""

from __future__ import annotations

from typing import Any, Dict, List

from .asymmetric_tolerance_check import check_asymmetric_tolerance
from .matcher import rule_applies
from .types import skipped

DIMENSION_TOLERANCE = "dimension_tolerance"


def run_asymmetric_tolerance_audit(
    parsed_attributes: List[Dict[str, Any]],
    rules: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """对 dimension_tolerance 标注执行 asymmetric_tolerance 结构化规则。"""
    out: List[Dict[str, Any]] = []
    for parsed in parsed_attributes:
        dim_id = str(parsed.get("normalized_attribute_id") or parsed.get("attribute_id") or "")
        if dim_id != DIMENSION_TOLERANCE:
            continue
        params = parsed.get("params") or {}
        parse_ok = bool(parsed.get("parse_ok"))
        ann_id = str(parsed.get("annotation_id") or "")
        crop = str(parsed.get("crop_path") or "")

        for rule in rules:
            if str(rule.get("condition_kind") or "") != "asymmetric_tolerance":
                continue
            applies, skip_reason = rule_applies(rule, dim_id=dim_id, params=params)
            if not applies:
                item = skipped(
                    rule,
                    reason=skip_reason,
                    dimension_type_id=dim_id,
                ).to_dict()
                _attach_annotation_meta(item, ann_id, crop)
                out.append(item)
                continue
            if not parse_ok:
                item = skipped(
                    rule,
                    reason="参数解析失败，无法执行非对称公差审核",
                    dimension_type_id=dim_id,
                ).to_dict()
                _attach_annotation_meta(item, ann_id, crop)
                out.append(item)
                continue

            for result in check_asymmetric_tolerance(rule, params):
                item = result.to_dict()
                _attach_annotation_meta(item, ann_id, crop)
                out.append(item)
    return out


def _attach_annotation_meta(item: Dict[str, Any], ann_id: str, crop: str) -> None:
    if ann_id:
        item["annotation_id"] = ann_id
    if crop:
        item["crop_path"] = crop
