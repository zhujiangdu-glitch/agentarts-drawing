# -*- coding: utf-8 -*-
"""结构化规则代码审核 runner：unified_drawing + rule_ids → ReviewReport dict。"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from audit_engine_service.adapters.di_dimension_parse import parse_dimension_row
from audit_engine_service.audit import run_audit, run_text_audit
from audit_engine_service.audit.asymmetric_tolerance_runner import run_asymmetric_tolerance_audit
from audit_engine_service.audit.fit_tolerance_runner import run_fit_tolerance_audit
from audit_engine_service.audit.symmetric_tolerance_runner import run_symmetric_tolerance_audit
from audit_engine_service.report_map import aggregate_engine_results, build_review_report
from audit_engine_service.rule_expand import (
    expand_rules_for_drawing_audit,
    expand_rules_for_text_audit,
    rule_to_dict,
)
from drawing_review_service.logging.job_context import job_logger


def _annotation_to_row(ann: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "annotation_id": ann.get("annotation_id") or "",
        "attribute_ids": list(ann.get("attribute_ids") or []),
        "content": ann.get("content") or "",
        "vlm_json": ann.get("vlm_json"),
        "vlm_summary": ann.get("vlm_summary") or "",
        "confidence": ann.get("confidence"),
        "source": ann.get("source") or "OCR",
        "bbox": ann.get("bbox"),
        "detection_box": ann.get("bbox"),
        "region": ann.get("region") or "",
        "index": 0,
        "crop_path": ann.get("crop_path") or "",
    }


def parse_annotations_for_audit(annotations: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """AnnotationRecord 字典列表 → run_audit 所需 parsed_attributes。"""
    out: List[Dict[str, Any]] = []
    for ann in annotations or []:
        if not isinstance(ann, dict):
            continue
        row = _annotation_to_row(ann)
        parsed = parse_dimension_row(row)
        for item in parsed:
            # 统一用规范化 id 作为 attribute_id，便于 rules_for_dimension 匹配
            norm = str(item.get("normalized_attribute_id") or item.get("attribute_id") or "")
            if norm:
                item["attribute_id"] = norm
            item["annotation_id"] = str(ann.get("annotation_id") or "")
            item["crop_path"] = str(ann.get("crop_path") or "")
            out.append(item)
    return out


def _text_areas_dict(unified: Dict[str, Any]) -> Dict[str, Any]:
    ta = unified.get("text_areas") or {}
    if not isinstance(ta, dict):
        return {}
    return {
        "title_block": list(ta.get("title_block") or []),
        "bom": list(ta.get("bom") or []),
        "revisions": list(ta.get("revisions") or []),
    }


def _attach_annotation_ids(
    engine_results: List[Dict[str, Any]],
    parsed_attributes: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """把解析上下文里的 annotation_id / crop_path 补到引擎结果（按 dimension 粗匹配）。"""
    by_dim: Dict[str, List[Dict[str, Any]]] = {}
    for p in parsed_attributes:
        dim = str(p.get("attribute_id") or "")
        by_dim.setdefault(dim, []).append(p)

    out: List[Dict[str, Any]] = []
    for r in engine_results:
        item = dict(r)
        if not item.get("annotation_id"):
            dim = str(item.get("dimension_type_id") or "")
            cands = by_dim.get(dim) or []
            if len(cands) == 1:
                item["annotation_id"] = cands[0].get("annotation_id") or ""
                item["crop_path"] = cands[0].get("crop_path") or ""
        out.append(item)
    return out


def _split_drawing_flat_rules(
    drawing_flat: List[Dict[str, Any]],
) -> tuple[
    List[Dict[str, Any]],
    List[Dict[str, Any]],
    List[Dict[str, Any]],
    List[Dict[str, Any]],
]:
    """标准数值/枚举规则 vs 公差配合 vs 对称/非对称公差结构化规则。"""
    standard: List[Dict[str, Any]] = []
    fit_tolerance: List[Dict[str, Any]] = []
    symmetric_tolerance: List[Dict[str, Any]] = []
    asymmetric_tolerance: List[Dict[str, Any]] = []
    for rule in drawing_flat:
        kind = str(rule.get("condition_kind") or "")
        if kind == "fit_tolerance":
            fit_tolerance.append(rule)
        elif kind == "symmetric_tolerance":
            symmetric_tolerance.append(rule)
        elif kind == "asymmetric_tolerance":
            asymmetric_tolerance.append(rule)
        else:
            standard.append(rule)
    return standard, fit_tolerance, symmetric_tolerance, asymmetric_tolerance


def _count_outcomes(engine_results: List[Dict[str, Any]]) -> Dict[str, int]:
    passed = sum(1 for x in engine_results if x.get("passed") and not x.get("skipped"))
    failed = sum(1 for x in engine_results if (not x.get("passed")) and not x.get("skipped"))
    skipped = sum(1 for x in engine_results if x.get("skipped"))
    return {"passed": passed, "failed": failed, "skipped": skipped, "total": len(engine_results)}


def run_code_audit(
    *,
    unified_drawing: Dict[str, Any],
    rules: List[Any],
    page_1based: int = 1,
    job_id: str = "",
    job_label: str = "",
    field_library: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """对结构化规则执行代码审核，返回 ReviewReport.to_dict() 形态。"""
    log = job_logger(
        __name__,
        job_id=job_id or None,
        job_label=job_label or None,
        stage="audit-engine",
    )
    t0 = time.perf_counter()
    rule_dicts = [rule_to_dict(r) for r in rules or []]
    rule_dicts = [
        r
        for r in rule_dicts
        if r and str(r.get("rule_category") or "").lower() in ("structured", "editor", "")
    ]
    # 仅保留确实有 conditions 的结构化
    structured = []
    for r in rule_dicts:
        payload = r.get("payload") if isinstance(r.get("payload"), dict) else {}
        conds = payload.get("conditions") or r.get("conditions") or []
        if conds or str(r.get("rule_category") or "").lower() == "structured":
            structured.append(r)

    rules_by_id = {
        str(r.get("id") or r.get("rule_id") or ""): r
        for r in structured
        if str(r.get("id") or r.get("rule_id") or "")
    }

    drawing_flat = expand_rules_for_drawing_audit(structured)
    text_flat = expand_rules_for_text_audit(structured)
    ann_count = len((unified_drawing or {}).get("annotations") or [])
    log.info(
        "开始代码审核 rules=%d drawing_conds=%d text_conds=%d annotations=%d page=%s",
        len(structured),
        len(drawing_flat),
        len(text_flat),
        ann_count,
        page_1based,
    )

    engine_results: List[Dict[str, Any]] = []

    if drawing_flat:
        standard_rules, fit_rules, symmetric_rules, asymmetric_rules = _split_drawing_flat_rules(
            drawing_flat,
        )
        log.info("绘图区：参数提取中… annotations=%d", ann_count)
        annotations = list((unified_drawing or {}).get("annotations") or [])
        parsed = parse_annotations_for_audit(annotations)
        ok = sum(1 for p in parsed if p.get("parse_ok"))
        log.info(
            "绘图区：参数提取完成 parsed=%d ok=%d，开始判定 std_conds=%d fit_conds=%d sym_conds=%d asym_conds=%d",
            len(parsed),
            ok,
            len(standard_rules),
            len(fit_rules),
            len(symmetric_rules),
            len(asymmetric_rules),
        )
        attached: List[Dict[str, Any]] = []
        if standard_rules:
            raw = run_audit(parsed, standard_rules)
            attached.extend(_attach_annotation_ids(raw, parsed))
        if fit_rules:
            fit_raw = run_fit_tolerance_audit(parsed, fit_rules)
            attached.extend(fit_raw)
        if symmetric_rules:
            sym_raw = run_symmetric_tolerance_audit(parsed, symmetric_rules)
            attached.extend(sym_raw)
        if asymmetric_rules:
            asym_raw = run_asymmetric_tolerance_audit(parsed, asymmetric_rules)
            attached.extend(asym_raw)
        engine_results.extend(attached)
        stats = _count_outcomes(attached)
        log.info(
            "绘图区判定结束 total=%d passed=%d failed=%d skipped=%d",
            stats["total"],
            stats["passed"],
            stats["failed"],
            stats["skipped"],
        )
    else:
        log.info("绘图区：无结构化条件，跳过")

    if text_flat:
        text_areas = _text_areas_dict(unified_drawing or {})
        log.info(
            "文本区：开始判定 text_conds=%d areas=%s",
            len(text_flat),
            {k: len(v or []) for k, v in text_areas.items()},
        )
        text_raw = run_text_audit(
            text_areas,
            text_flat,
            page_1based=page_1based,
            field_library=field_library,
        )
        engine_results.extend(text_raw)
        stats = _count_outcomes(text_raw)
        log.info(
            "文本区判定结束 total=%d passed=%d failed=%d skipped=%d",
            stats["total"],
            stats["passed"],
            stats["failed"],
            stats["skipped"],
        )
    else:
        log.info("文本区：无结构化条件，跳过")

    result_dicts = aggregate_engine_results(
        rules_by_id=rules_by_id,
        engine_results=engine_results,
    )
    elapsed = time.perf_counter() - t0
    for r in result_dicts:
        r["elapsed_sec"] = round(elapsed / max(len(result_dicts), 1), 4)
        if job_id:
            r.setdefault("raw_response", "")
        log.info(
            "规则结果 rule_id=%s name=%s status=%s summary=%s",
            r.get("rule_id"),
            r.get("rule_name"),
            r.get("audit_status"),
            (r.get("audit_summary") or "")[:120],
        )
    report = build_review_report(result_dicts)
    report["job_id"] = job_id
    report["job_label"] = job_label
    report["engine"] = "audit-engine"
    log.info(
        "代码审核结束 overall=%s rules=%d elapsed=%.2fs summary=%s",
        report.get("overall_status"),
        len(result_dicts),
        elapsed,
        report.get("summary"),
    )
    return report


def run_audit_from_registry(
    cfg: Any,
    unified_drawing: Dict[str, Any],
    rule_ids: List[str],
    *,
    job_id: str = "",
    job_label: str = "",
    page_1based: int = 1,
    field_library: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """从 RuleRegistry 取规则并审核（服务入口）。"""
    from drawing_review_service.rules.registry import RuleRegistry

    log = job_logger(
        __name__,
        job_id=job_id or None,
        job_label=job_label or None,
        stage="audit-engine",
    )
    registry = RuleRegistry(cfg.rules_dir)
    rules = []
    skipped_nl = 0
    missing = 0
    for rid in rule_ids:
        rule = registry.get_rule(rid)
        if rule is None:
            missing += 1
            log.warning("规则不存在 rule_id=%s", rid)
            continue
        if not getattr(rule, "enabled", True):
            log.info("规则已禁用，跳过 rule_id=%s", rid)
            continue
        cat = getattr(rule, "rule_category", None)
        cat_v = cat.value if hasattr(cat, "value") else str(cat or "")
        if str(cat_v).lower() != "structured":
            skipped_nl += 1
            continue
        rules.append(rule)
    log.info(
        "加载规则完成 requested=%d structured=%d skipped_non_structured=%d missing=%d",
        len(rule_ids),
        len(rules),
        skipped_nl,
        missing,
    )
    return run_code_audit(
        unified_drawing=unified_drawing,
        rules=rules,
        page_1based=page_1based,
        job_id=job_id,
        job_label=job_label,
        field_library=field_library,
    )
