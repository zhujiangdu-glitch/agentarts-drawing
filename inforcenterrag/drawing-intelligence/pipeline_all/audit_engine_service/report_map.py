# -*- coding: utf-8 -*-
"""将引擎逐条 AuditResult 聚合为 gateway ReviewReport 形态。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional


def _rule_meta(rule: Any) -> Dict[str, Any]:
    if hasattr(rule, "to_dict"):
        d = rule.to_dict()
    elif isinstance(rule, dict):
        d = rule
    else:
        d = {}
    dim_ids: List[str] = []
    for c in d.get("conditions") or []:
        if not isinstance(c, dict):
            continue
        raw = c.get("dimensionType")
        if isinstance(raw, dict):
            tid = str(raw.get("id") or "").strip()
        else:
            tid = str(raw or "").strip()
        if tid and tid not in dim_ids:
            dim_ids.append(tid)
    return {
        "rule_id": str(d.get("rule_id") or d.get("id") or ""),
        "rule_name": str(d.get("name") or d.get("rule_id") or d.get("id") or ""),
        "severity": str(d.get("severity") or "WARNING"),
        "review_area": str(d.get("review_area") or ""),
        "modification_suggestion": str(d.get("modification_suggestion") or ""),
        "package_id": str(d.get("package_id") or ""),
        "dimension_type_ids": dim_ids,
    }


def _row_locators(item: Dict[str, Any]) -> tuple[Optional[int], str]:
    """引擎内部 row_index → 对外 item_ref / field_index（与模型审核一致）。"""
    row_index = item.get("row_index")
    if row_index is None or not isinstance(row_index, int) or row_index < 0:
        return None, ""
    return row_index, f"row:{row_index}"


def _field_detail_name(item: Dict[str, Any]) -> str:
    field = str(item.get("audit_item_id") or "")
    row_index = item.get("row_index")
    if row_index is not None and isinstance(row_index, int):
        row_ref = f"第 {row_index + 1} 行"
        return f"{row_ref} {field}".strip() if field else row_ref
    return field


def _append_item_detail_row(
    item_details: List[Dict[str, str]],
    item: Dict[str, Any],
    *,
    status: str,
) -> None:
    reason = str(item.get("message") or item.get("skip_reason") or ("通过" if status == "PASS" else "未通过"))
    if status == "SKIP" and not reason:
        reason = "跳过审核"
    detail_row: Dict[str, str] = {
        "status": status,
        "item_status": status,
        "message": reason,
        "reason": reason,
        "actual": "" if item.get("actual_value") is None else str(item.get("actual_value")),
    }
    ann_id = str(item.get("annotation_id") or "")
    if ann_id:
        detail_row["annotation_id"] = ann_id
    row_idx, item_ref = _row_locators(item)
    prop = str(item.get("audit_item_id") or "").strip()
    if item_ref:
        detail_row["item_ref"] = item_ref
        detail_row["field_name"] = f"{item_ref} {prop}".strip() if prop else item_ref
    else:
        field = _field_detail_name(item)
        if field:
            detail_row["field_name"] = field
    item_details.append(detail_row)


def aggregate_engine_results(
    *,
    rules_by_id: Dict[str, Any],
    engine_results: List[Dict[str, Any]],
    annotation_ctx: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """按 rule_id 聚合；跳过项不计入失败。返回 ReviewReport.results 元素字典列表。"""
    annotation_ctx = annotation_ctx or {}
    buckets: Dict[str, List[Dict[str, Any]]] = {}
    for item in engine_results or []:
        if not isinstance(item, dict):
            continue
        rid = str(item.get("rule_id") or "")
        if not rid:
            continue
        buckets.setdefault(rid, []).append(item)

    out: List[Dict[str, Any]] = []
    # 保证请求的规则都有结果槽（即使引擎未命中任何标注）
    all_ids = list(dict.fromkeys([*rules_by_id.keys(), *buckets.keys()]))
    for rid in all_ids:
        meta = _rule_meta(rules_by_id.get(rid) or {"rule_id": rid, "id": rid})
        items = buckets.get(rid) or []
        active = [x for x in items if not x.get("skipped")]
        failed = [x for x in active if not x.get("passed")]
        passed = [x for x in active if x.get("passed")]
        skipped = [x for x in items if x.get("skipped")]

        if failed:
            status = "FAIL"
        elif passed:
            status = "PASS"
        elif skipped:
            status = "SKIP"
        else:
            status = "PASS"

        issue_list: List[Dict[str, Any]] = []
        item_details: List[Dict[str, str]] = []
        for x in failed:
            reason = str(x.get("message") or "未通过")
            detail: Dict[str, Any] = {"reason": reason}
            ann_id = str(x.get("annotation_id") or "")
            if not ann_id:
                # 引擎结果可能未带 annotation_id，尝试从上下文按维度匹配
                dim = str(x.get("dimension_type_id") or "")
                ctx = annotation_ctx.get(dim) or {}
                ann_id = str(ctx.get("annotation_id") or "")
            if ann_id:
                detail["annotation_id"] = ann_id
            crop = str(x.get("crop_path") or "")
            if crop:
                detail["crop_path"] = crop
            area = str(x.get("review_area") or meta["review_area"] or "")
            if area:
                detail["target_area"] = area
            row_idx, item_ref = _row_locators(x)
            prop = str(x.get("audit_item_id") or "").strip()
            if item_ref:
                detail["item_ref"] = item_ref
                detail["field_index"] = row_idx
                detail["field_name"] = f"{item_ref} {prop}".strip() if prop else _field_detail_name(x)
            else:
                field = _field_detail_name(x)
                if field:
                    detail["field_name"] = field
            issue_list.append(detail)
            _append_item_detail_row(item_details, x, status="FAIL")
        for x in passed:
            _append_item_detail_row(item_details, x, status="PASS")
        for x in skipped:
            _append_item_detail_row(item_details, x, status="SKIP")

        if failed:
            summary = f"代码审核未通过 {len(failed)} 项"
            if passed:
                summary += f"；通过 {len(passed)} 项"
            if skipped:
                summary += f"；跳过 {len(skipped)} 项"
        elif passed:
            summary = f"代码审核通过（{len(passed)} 项）"
            if skipped:
                summary += f"；跳过 {len(skipped)} 项"
        elif skipped:
            summary = f"代码审核无适用对象（跳过 {len(skipped)} 项）"
        else:
            summary = "代码审核无匹配对象（视为通过）"

        suggestion = meta["modification_suggestion"]
        if not suggestion:
            for x in failed:
                s = str(x.get("suggestion") or "").strip()
                if s:
                    suggestion = s
                    break

        rule_type = (
            "KNOWN_ANNOTATION"
            if meta["review_area"] == "drawing_area"
            else "TEXT_AREA"
        )
        dim_ids = list(meta.get("dimension_type_ids") or [])
        if not dim_ids:
            for x in items:
                tid = str(x.get("dimension_type_id") or "").strip()
                if tid and tid not in dim_ids:
                    dim_ids.append(tid)
        if meta["review_area"] == "drawing_area" and dim_ids:
            target = ",".join(dim_ids)
        else:
            target = meta["review_area"]
        out.append(
            {
                "rule_id": meta["rule_id"] or rid,
                "rule_name": meta["rule_name"] or rid,
                "rule_type": rule_type,
                "target": target,
                "severity": meta["severity"],
                "audit_status": status,
                "issue_list": issue_list,
                "item_details": item_details,
                "audit_summary": summary,
                "modification_suggestion": suggestion,
                "raw_response": "",
                "elapsed_sec": 0.0,
                "batch_count": 1,
                "package_id": meta["package_id"],
                "package_name": "",
                "audit_engine": "code",
            }
        )
    return out


def build_review_report(result_dicts: List[Dict[str, Any]]) -> Dict[str, Any]:
    fail_count = sum(1 for r in result_dicts if r.get("audit_status") == "FAIL")
    skip_count = sum(1 for r in result_dicts if r.get("audit_status") == "SKIP")
    return {
        "overall_status": "FAIL" if fail_count else "PASS",
        "results": result_dicts,
        "summary": {
            "total_rules": len(result_dicts),
            "passed": sum(1 for r in result_dicts if r.get("audit_status") == "PASS"),
            "failed": fail_count,
            "skipped": skip_count,
        },
    }
