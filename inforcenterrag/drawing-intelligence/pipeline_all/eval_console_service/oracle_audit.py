"""审核结论 vs GT-C：缺 / 多 / 该跳过 / 错。

同一套分类可用于：
- 真值送审（输入 GT-E / 标注全量包）→ 近似评审核节点；
- 普通推理 Run → 评链路落到审核结论（含上游误差）。

无 GT-C 的规则不计分母。
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Sequence

GT_C_STATUSES = frozenset({"PASS", "FAIL", "SKIP"})


def _status(raw: Any) -> str:
    return str(raw or "").upper()


def classify_oracle_row(pred_status: str, expected_status: str) -> Optional[str]:
    """相对 GT-C 给一条规则/实例打标签。无真值返回 None。

    - missing：缺（该有 PASS/FAIL，输出没有或变成 SKIP）
    - extra：多（该 SKIP，却给出 PASS/FAIL）
    - skip_ok：该跳过（双方都是 SKIP）
    - content_ok：双方都送审且 PASS/FAIL 一致
    - content_wrong：错（双方都送审，PASS/FAIL 不一致）
    """
    exp = _status(expected_status)
    if exp not in GT_C_STATUSES:
        return None
    pred = _status(pred_status)
    pred_audited = pred in {"PASS", "FAIL"}
    exp_audited = exp in {"PASS", "FAIL"}
    if exp_audited and not pred_audited:
        return "missing"
    if (not exp_audited) and pred_audited:
        return "extra"
    if exp_audited and pred_audited:
        return "content_ok" if pred == exp else "content_wrong"
    return "skip_ok"


def summarize_oracle_rows(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """聚合 classify 结果。"""
    counts = {
        "missing": 0,
        "extra": 0,
        "skip_ok": 0,
        "content_ok": 0,
        "content_wrong": 0,
        "unlabeled": 0,
    }
    scored = 0
    for row in rows:
        kind = row.get("kind")
        if kind not in counts:
            counts["unlabeled"] += 1
            continue
        if kind == "unlabeled":
            counts["unlabeled"] += 1
            continue
        counts[kind] += 1
        scored += 1

    def _rate(n: int, denom: int) -> Optional[float]:
        return round(n / denom, 4) if denom else None

    content_audited = counts["content_ok"] + counts["content_wrong"]
    return {
        "scored_n": scored,
        "unlabeled_n": counts["unlabeled"],
        "missing_n": counts["missing"],
        "extra_n": counts["extra"],
        "skip_ok_n": counts["skip_ok"],
        "content_ok_n": counts["content_ok"],
        "content_wrong_n": counts["content_wrong"],
        "content_audited_n": content_audited,
        "missing_rate": _rate(counts["missing"], scored),
        "extra_rate": _rate(counts["extra"], scored),
        "skip_ok_rate": _rate(counts["skip_ok"], scored),
        # 内容对/错：只在「双方都送审」里算比例（不含该跳过 / 漏审 / 多审）
        "content_ok_rate": _rate(counts["content_ok"], content_audited),
        "content_wrong_rate": _rate(counts["content_wrong"], content_audited),
        "note": (
            "缺/漏审、多/多审、该跳过：分母=已标 GT-C 的全部条目。"
            "内容对/错：分母=双方都送审（PASS/FAIL）的条目，不含该跳过。"
            "缺/漏审=该审却跳过；多/多审=该跳却送审；该跳过=双方 SKIP；"
            "错=双方都送审但 PASS/FAIL 不一致。"
        ),
    }


def iter_oracle_rule_rows(
    *,
    drawing_id: str,
    pred_results: Iterable[Dict[str, Any]],
    gt_c_by_rule: Dict[str, Any],
    text_rule_ids: Optional[Iterable[str]] = None,
) -> List[Dict[str, Any]]:
    """按规则对齐 pred 与 GT-C。text_rule_ids 给定时只保留文本规则。"""
    allow = {str(x) for x in (text_rule_ids or []) if x} if text_rule_ids is not None else None
    pred_by: Dict[str, str] = {}
    for r in pred_results or []:
        if not isinstance(r, dict):
            continue
        rid = str(r.get("rule_id") or "")
        if not rid:
            continue
        if allow is not None and rid not in allow:
            continue
        pred_by[rid] = _status(r.get("audit_status"))

    ids = set(pred_by)
    for rid, gt in (gt_c_by_rule or {}).items():
        sid = str(rid)
        if allow is not None and sid not in allow:
            continue
        if gt:
            ids.add(sid)

    rows: List[Dict[str, Any]] = []
    for rid in sorted(ids):
        gt = (gt_c_by_rule or {}).get(rid) or {}
        if isinstance(gt, dict) and gt.get("pending_review"):
            rows.append(
                {
                    "drawing_id": drawing_id,
                    "rule_id": rid,
                    "pred": pred_by.get(rid) or "—",
                    "expected": _status(gt.get("expected_status")) or "—",
                    "kind": "unlabeled",
                    "grain": "rule",
                    "pending_review": True,
                }
            )
            continue
        exp = _status(gt.get("expected_status") if isinstance(gt, dict) else "")
        pred = pred_by.get(rid) or ""
        kind = classify_oracle_row(pred, exp)
        if kind is None:
            kind = "unlabeled"
        rows.append(
            {
                "drawing_id": drawing_id,
                "rule_id": rid,
                "pred": pred or "—",
                "expected": exp or "—",
                "kind": kind,
                "grain": "rule",
            }
        )
    return rows


def _pred_items_by_ann(result: Dict[str, Any]) -> Dict[str, str]:
    """标注规则 pred → annotation_id → PASS/FAIL/SKIP。"""
    out: Dict[str, str] = {}
    for item in result.get("item_details") or []:
        if not isinstance(item, dict):
            continue
        aid = str(item.get("annotation_id") or "").strip()
        if not aid:
            continue
        st = _status(item.get("item_status") or item.get("status"))
        if st in {"PASS", "FAIL", "SKIP"}:
            out[aid] = st
    if not out:
        st = _status(result.get("audit_status"))
        if st in {"PASS", "FAIL", "SKIP"}:
            out[""] = st
    return out


def iter_oracle_annotation_rows(
    *,
    drawing_id: str,
    pred_results: Iterable[Dict[str, Any]],
    gt_c_by_rule: Dict[str, Any],
    annotation_rule_ids: Optional[Iterable[str]] = None,
) -> List[Dict[str, Any]]:
    """标注规则：按实例（per_annotation）对齐 pred 与 GT-C。"""
    allow = (
        {str(x) for x in (annotation_rule_ids or []) if x}
        if annotation_rule_ids is not None
        else None
    )
    pred_by_rule: Dict[str, Dict[str, str]] = {}
    for r in pred_results or []:
        if not isinstance(r, dict):
            continue
        rid = str(r.get("rule_id") or "")
        if not rid:
            continue
        if allow is not None and rid not in allow:
            continue
        pred_by_rule[rid] = _pred_items_by_ann(r)

    rule_ids = set(pred_by_rule)
    for rid, gt in (gt_c_by_rule or {}).items():
        sid = str(rid)
        if allow is not None and sid not in allow:
            continue
        if gt:
            rule_ids.add(sid)

    rows: List[Dict[str, Any]] = []
    for rid in sorted(rule_ids):
        gt = (gt_c_by_rule or {}).get(rid) or {}
        if not isinstance(gt, dict):
            continue
        rule_pending = bool(gt.get("pending_review"))
        instances = [x for x in (gt.get("per_annotation") or []) if isinstance(x, dict)]
        pred_map = pred_by_rule.get(rid) or {}
        if instances:
            for inst in instances:
                aid = str(inst.get("annotation_id") or inst.get("gt_id") or "").strip()
                exp = _status(inst.get("expected") or inst.get("expected_status"))
                pred = pred_map.get(aid) or ""
                if not pred and len(pred_map) == 1:
                    pred = next(iter(pred_map.values()))
                if rule_pending or bool(inst.get("pending_review")):
                    kind = "unlabeled"
                else:
                    kind = classify_oracle_row(pred, exp)
                    if kind is None:
                        kind = "unlabeled"
                rows.append(
                    {
                        "drawing_id": drawing_id,
                        "rule_id": rid,
                        "annotation_id": aid or "—",
                        "pred": pred or "—",
                        "expected": exp or "—",
                        "kind": kind,
                        "grain": "instance",
                        "pending_review": rule_pending or bool(inst.get("pending_review")),
                    }
                )
        else:
            exp = _status(gt.get("expected_status"))
            sts = list(pred_map.values())
            if any(s == "FAIL" for s in sts):
                pred = "FAIL"
            elif any(s == "PASS" for s in sts):
                pred = "PASS"
            elif sts and all(s == "SKIP" for s in sts):
                pred = "SKIP"
            else:
                pred = ""
            if rule_pending:
                kind = "unlabeled"
            else:
                kind = classify_oracle_row(pred, exp)
                if kind is None:
                    kind = "unlabeled"
            rows.append(
                {
                    "drawing_id": drawing_id,
                    "rule_id": rid,
                    "annotation_id": "—",
                    "pred": pred or "—",
                    "expected": exp or "—",
                    "kind": kind,
                    "grain": "rule",
                    "pending_review": rule_pending,
                }
            )
    return rows
