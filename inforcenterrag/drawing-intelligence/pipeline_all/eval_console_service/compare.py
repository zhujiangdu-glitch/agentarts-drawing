"""Run 对比：同 dataset 下 baseline vs candidate 的 GT-C Δ。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, TYPE_CHECKING

from eval_console_service.report import compare_gt_c

if TYPE_CHECKING:
    from eval_console_service.runs import RunStore


def _pred_map(store: "RunStore", run_id: str, drawing_id: str) -> Dict[str, str]:
    try:
        trace = store.drawing_trace(run_id, drawing_id)
    except Exception:  # noqa: BLE001
        return {}
    pred = trace.get("pred_report") or {}
    out: Dict[str, str] = {}
    for r in pred.get("results") or []:
        rid = str(r.get("rule_id") or "")
        if rid:
            out[rid] = str(r.get("audit_status") or "").upper()
    return out


def compare_runs(store: "RunStore", baseline_id: str, candidate_id: str) -> Dict[str, Any]:
    base = store.get_run(baseline_id)
    cand = store.get_run(candidate_id)
    if str(base.get("dataset_id")) != str(cand.get("dataset_id")):
        raise ValueError("两次 run 的 dataset_id 必须相同")
    dataset_id = str(base.get("dataset_id"))
    drawings = sorted(
        {
            str(d.get("drawing_id"))
            for d in (base.get("drawings") or []) + (cand.get("drawings") or [])
            if d.get("drawing_id")
        }
    )
    rows: List[Dict[str, Any]] = []
    improved = regressed = same = missing = 0
    for did in drawings:
        bp = _pred_map(store, baseline_id, did)
        cp = _pred_map(store, candidate_id, did)
        rule_ids = sorted(set(bp) | set(cp))
        for rid in rule_ids:
            b_st = bp.get(rid)
            c_st = cp.get(rid)
            gt = store.datasets.read_gt_c(dataset_id, did, rid)
            exp = str((gt or {}).get("expected_status") or "").upper() if gt else ""
            b_ok: Optional[bool] = compare_gt_c(b_st or "", exp) if gt and b_st else None
            c_ok: Optional[bool] = compare_gt_c(c_st or "", exp) if gt and c_st else None
            delta = "n/a"
            if b_ok is None or c_ok is None:
                missing += 1
                delta = "missing_gt_or_pred"
            elif b_ok == c_ok:
                same += 1
                delta = "same"
            elif c_ok and not b_ok:
                improved += 1
                delta = "improved"
            else:
                regressed += 1
                delta = "regressed"
            rows.append(
                {
                    "drawing_id": did,
                    "rule_id": rid,
                    "baseline_pred": b_st or "",
                    "candidate_pred": c_st or "",
                    "expected": exp or "(无GT)",
                    "delta": delta,
                }
            )
    return {
        "baseline_run_id": baseline_id,
        "candidate_run_id": candidate_id,
        "dataset_id": dataset_id,
        "summary": {
            "improved": improved,
            "regressed": regressed,
            "same": same,
            "missing_gt_or_pred": missing,
            "rows": len(rows),
        },
        "rows": rows,
    }
