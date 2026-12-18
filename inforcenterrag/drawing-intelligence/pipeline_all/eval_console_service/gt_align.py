"""GT 完整性对齐：ExpectedAudited + GT↔pred 匹配。

宇宙来自 ``gt/instances.json``（GT-B）；pred 来自 unified annotations / item_details。
规则带 ``annotation_type`` 时，须 GT-G 细类（``attributes.tolerance_feature``）一致才计入 ExpectedAudited。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from eval_console_service.gt_instances import bbox_iou, normalize_class_id
from eval_console_service.gt_vlm import inst_tolerance_feature, normalize_tolerance_feature

DEFAULT_IOU = 0.5


def _rule_is_annotation(rule: Dict[str, Any]) -> bool:
    rt = str(rule.get("rule_type") or "").upper()
    return "ANNOTATION" in rt


def _rule_target_ids(rule: Dict[str, Any]) -> List[str]:
    raw = (
        rule.get("target_area_or_class")
        or rule.get("target")
        or rule.get("dimension_type_id")
        or ""
    )
    tid = normalize_class_id(str(raw))
    if not tid:
        return []
    # 检测粗类别名
    aliases = {
        "gdt": "geometric_tolerance",
        "dimension": "dimension_tolerance",
    }
    tid = aliases.get(tid, tid)
    return [tid]


def _rule_subtype_value(rule: Dict[str, Any]) -> str:
    """规则 annotation_type.value → tolerance_feature enum。"""
    raw = rule.get("annotation_type")
    if isinstance(raw, dict):
        return normalize_tolerance_feature(raw.get("value") or raw.get("label_zh") or "")
    if isinstance(raw, str):
        return normalize_tolerance_feature(raw)
    return ""


def gt_instance_matches_rule_target(inst: Dict[str, Any], rule: Dict[str, Any]) -> bool:
    """GT 实例是否适用该规则：先粗类，再（若规则有细类）对齐 GT-G。

    - 无 ``annotation_type``：仅粗类
    - 有细类且 GT 已标 ``tolerance_feature``：须相等才命中
    - 有细类但 GT 未标：不计 ExpectedAudited（推动在 GT-G 页补全）
    """
    if not _rule_is_annotation(rule):
        return False
    class_id = normalize_class_id(str(inst.get("class_id") or inst.get("class_zh") or ""))
    targets = set(_rule_target_ids(rule))
    if not class_id or not targets:
        return False
    if class_id not in targets:
        return False
    want = _rule_subtype_value(rule)
    if not want:
        return True
    got = inst_tolerance_feature(inst)
    if not got:
        return False
    return got == want


def build_expected_audit_plan(
    instances_doc: Dict[str, Any],
    rules: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """对规则包 × GT 实例生成应送审 / 应跳过计划。"""
    anns = [a for a in (instances_doc.get("annotations") or []) if isinstance(a, dict)]
    per_rule: List[Dict[str, Any]] = []
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        if not _rule_is_annotation(rule):
            continue
        rid = str(rule.get("rule_id") or rule.get("id") or "")
        if not rid:
            continue
        matched = [a for a in anns if gt_instance_matches_rule_target(a, rule)]
        subtype = _rule_subtype_value(rule)
        has_subtype = bool(subtype)
        entry = {
            "rule_id": rid,
            "rule_name": rule.get("name") or rule.get("rule_name") or rid,
            "target": (_rule_target_ids(rule) or [""])[0],
            "annotation_type_value": subtype or None,
            "has_annotation_type": has_subtype,
            "applicability": "fine" if has_subtype else "coarse",
            "expected_audited": [
                {
                    "gt_ann_id": a.get("gt_ann_id"),
                    "class_id": a.get("class_id"),
                    "class_zh": a.get("class_zh"),
                    "tolerance_feature": inst_tolerance_feature(a) or None,
                    "bbox": a.get("bbox"),
                }
                for a in matched
            ],
            "expected_status": "SKIP" if not matched else "AUDITED",
        }
        per_rule.append(entry)

    expected_n = sum(len(r["expected_audited"]) for r in per_rule)
    skip_n = sum(1 for r in per_rule if r["expected_status"] == "SKIP")
    return {
        "drawing_id": instances_doc.get("drawing_id") or "",
        "rules_n": len(per_rule),
        "expected_audited_n": expected_n,
        "expected_skip_rules_n": skip_n,
        "per_rule": per_rule,
    }


def _pred_ann_bbox(p: Dict[str, Any]) -> Optional[List[float]]:
    bb = p.get("bbox") or p.get("box_page") or p.get("box_page_norm")
    if isinstance(bb, (list, tuple)) and len(bb) >= 4:
        return [float(x) for x in bb[:4]]
    boxes = p.get("box_regions") or []
    if boxes and isinstance(boxes[0], (list, tuple)) and len(boxes[0]) >= 4:
        return [float(x) for x in boxes[0][:4]]
    return None


def _pred_class_id(p: Dict[str, Any]) -> str:
    return normalize_class_id(
        str(p.get("class_name") or p.get("class_id") or p.get("label") or "")
    )


def match_gt_pred_annotations(
    instances_doc: Dict[str, Any],
    pred_annotations: Sequence[Dict[str, Any]],
    *,
    iou_thresh: float = DEFAULT_IOU,
    require_class: bool = False,
) -> Dict[str, Any]:
    """GT 实例 ↔ pred 标注框一对一贪心匹配（按 IoU）。"""
    gts = [a for a in (instances_doc.get("annotations") or []) if isinstance(a, dict) and a.get("bbox")]
    preds = [p for p in pred_annotations if isinstance(p, dict)]
    pairs: List[Tuple[float, int, int]] = []
    for gi, g in enumerate(gts):
        gb = g.get("bbox")
        gc = normalize_class_id(str(g.get("class_id") or ""))
        for pi, p in enumerate(preds):
            pb = _pred_ann_bbox(p)
            if not pb:
                continue
            if require_class:
                pc = _pred_class_id(p)
                if gc and pc and gc != pc:
                    # 允许 gdt ↔ geometric_tolerance 已在 normalize 中统一
                    if gc != pc:
                        continue
            iou = bbox_iou(gb, pb)
            if iou >= iou_thresh:
                pairs.append((iou, gi, pi))
    pairs.sort(reverse=True, key=lambda x: x[0])
    used_g: set = set()
    used_p: set = set()
    links: List[Dict[str, Any]] = []
    for iou, gi, pi in pairs:
        if gi in used_g or pi in used_p:
            continue
        used_g.add(gi)
        used_p.add(pi)
        g, p = gts[gi], preds[pi]
        links.append(
            {
                "status": "TP",
                "gt_ann_id": g.get("gt_ann_id"),
                "pred_ann_id": str(p.get("annotation_id") or p.get("id") or ""),
                "iou": round(iou, 4),
                "gt_class_id": g.get("class_id"),
                "gt_class_zh": g.get("class_zh") or "",
                "pred_class_id": _pred_class_id(p),
                "gt_bbox": g.get("bbox"),
                "pred_bbox": _pred_ann_bbox(p),
            }
        )
    for gi, g in enumerate(gts):
        if gi in used_g:
            continue
        links.append(
            {
                "status": "FN",
                "gt_ann_id": g.get("gt_ann_id"),
                "pred_ann_id": "",
                "iou": 0.0,
                "gt_class_id": g.get("class_id"),
                "gt_class_zh": g.get("class_zh") or "",
                "pred_class_id": "",
                "gt_bbox": g.get("bbox"),
                "pred_bbox": None,
            }
        )
    for pi, p in enumerate(preds):
        if pi in used_p:
            continue
        if not _pred_ann_bbox(p):
            continue
        links.append(
            {
                "status": "FP",
                "gt_ann_id": "",
                "pred_ann_id": str(p.get("annotation_id") or p.get("id") or ""),
                "iou": 0.0,
                "gt_class_id": "",
                "gt_class_zh": "",
                "pred_class_id": _pred_class_id(p),
                "gt_bbox": None,
                "pred_bbox": _pred_ann_bbox(p),
            }
        )
    tp = sum(1 for x in links if x["status"] == "TP")
    fn = sum(1 for x in links if x["status"] == "FN")
    fp = sum(1 for x in links if x["status"] == "FP")
    denom = tp + fn
    return {
        "drawing_id": instances_doc.get("drawing_id") or "",
        "iou_thresh": iou_thresh,
        "links": links,
        "summary": {
            "gt_n": len(gts),
            "pred_n": len([p for p in preds if _pred_ann_bbox(p)]),
            "tp": tp,
            "fn": fn,
            "fp": fp,
            "coverage": round(tp / denom, 4) if denom else None,
            "precision": round(tp / (tp + fp), 4) if (tp + fp) else None,
        },
    }


def build_completeness_report(
    *,
    instances_doc: Dict[str, Any],
    expected_plan: Dict[str, Any],
    align_doc: Dict[str, Any],
    pred_results: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """汇总完整性报告：检测覆盖 + 规则级应审/应跳过 vs pred 规则结论。"""
    gt_to_pred = {
        str(x.get("gt_ann_id")): x
        for x in (align_doc.get("links") or [])
        if x.get("status") == "TP" and x.get("gt_ann_id")
    }
    rule_rows: List[Dict[str, Any]] = []
    pred_by_rule = {}
    for r in pred_results or []:
        if isinstance(r, dict) and r.get("rule_id"):
            pred_by_rule[str(r.get("rule_id"))] = r

    for pr in expected_plan.get("per_rule") or []:
        rid = str(pr.get("rule_id") or "")
        expected_ids = [str(x.get("gt_ann_id")) for x in (pr.get("expected_audited") or [])]
        tp_ids = [gid for gid in expected_ids if gid in gt_to_pred]
        fn_ids = [gid for gid in expected_ids if gid not in gt_to_pred]
        pred_r = pred_by_rule.get(rid) or {}
        pred_st = str(pred_r.get("audit_status") or "").upper()
        exp_st = str(pr.get("expected_status") or "")
        if exp_st == "SKIP":
            skip_status = "SKIP_OK" if pred_st in {"", "SKIP"} else "SKIP_BAD"
        else:
            skip_status = ""
        rule_rows.append(
            {
                "rule_id": rid,
                "rule_name": pr.get("rule_name"),
                "expected_status": exp_st,
                "pred_status": pred_st or None,
                "skip_consistency": skip_status or None,
                "expected_audited_n": len(expected_ids),
                "matched_n": len(tp_ids),
                "missing_gt_ann_ids": fn_ids,
                "coverage": round(len(tp_ids) / len(expected_ids), 4) if expected_ids else None,
            }
        )

    det = align_doc.get("summary") or {}
    return {
        "drawing_id": instances_doc.get("drawing_id") or "",
        "detection": det,
        "rules": rule_rows,
        "summary": {
            "expected_audited_n": expected_plan.get("expected_audited_n"),
            "expected_skip_rules_n": expected_plan.get("expected_skip_rules_n"),
            "detection_coverage": det.get("coverage"),
            "detection_fn": det.get("fn"),
            "detection_fp": det.get("fp"),
            "skip_ok_n": sum(1 for r in rule_rows if r.get("skip_consistency") == "SKIP_OK"),
            "skip_bad_n": sum(1 for r in rule_rows if r.get("skip_consistency") == "SKIP_BAD"),
        },
    }
