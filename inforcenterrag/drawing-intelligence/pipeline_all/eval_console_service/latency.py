"""§7 耗时：从 run manifest / timing 汇总 P50/P95。"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence


def _percentile(sorted_vals: Sequence[float], p: float) -> Optional[float]:
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    k = (len(sorted_vals) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return float(sorted_vals[int(k)])
    return float(sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f))


def summarize_latencies(samples_sec: List[float]) -> Dict[str, Any]:
    vals = sorted(float(x) for x in samples_sec if x is not None and x >= 0)
    if not vals:
        return {"count": 0, "mean": None, "p50": None, "p95": None, "max": None}
    mean = sum(vals) / len(vals)
    return {
        "count": len(vals),
        "mean": round(mean, 3),
        "p50": round(_percentile(vals, 50) or 0, 3),
        "p95": round(_percentile(vals, 95) or 0, 3),
        "max": round(vals[-1], 3),
    }


def _f(v: Any) -> Optional[float]:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def latency_from_manifest(man: Dict[str, Any]) -> Dict[str, Any]:
    """从 drawings[].timing 汇总有效耗时 / 排队 / 含排队合计与分轨。

    另附 ``run_total_sec``：整次 Run 墙钟（created_at → finished_at；进行中则到现在）。
    """
    active_samples: List[float] = []
    queue_samples: List[float] = []
    with_queue_samples: List[float] = []
    by_stage: Dict[str, List[float]] = {}
    per_drawing = []
    stage_keys = (
        "parse_text_sec",
        "parse_ann_sec",
        "audit_text_sec",
        "audit_ann_sec",
        "parse_sec",
        "audit_sec",
    )
    for d in man.get("drawings") or []:
        timing = d.get("timing") or {}
        stages = timing.get("stages") if isinstance(timing.get("stages"), dict) else {}
        active = _f(stages.get("active_sec"))
        if active is None:
            active = _f(timing.get("wall_sec"))
        queue = _f(stages.get("queue_wait_sec"))
        with_q = _f(stages.get("elapsed_with_queue_sec"))
        if with_q is None and active is not None and queue is not None:
            with_q = round(active + queue, 3)
        if active is not None:
            active_samples.append(active)
        if queue is not None:
            queue_samples.append(queue)
        if with_q is not None:
            with_queue_samples.append(with_q)
        for k in stage_keys:
            v = _f(stages.get(k))
            if v is not None:
                by_stage.setdefault(k, []).append(v)
        per_drawing.append(
            {
                "drawing_id": d.get("drawing_id"),
                "status": d.get("status"),
                "active_sec": active,
                "queue_wait_sec": queue,
                "elapsed_with_queue_sec": with_q,
                "wall_sec": timing.get("wall_sec"),
                "parse_text_sec": _f(stages.get("parse_text_sec")),
                "parse_ann_sec": _f(stages.get("parse_ann_sec")),
                "audit_text_sec": _f(stages.get("audit_text_sec")),
                "audit_ann_sec": _f(stages.get("audit_ann_sec")),
                "failure_class": d.get("failure_class") or "",
                "reuse_parse": bool(d.get("reuse_parse")),
            }
        )
    stage_summary = {k: summarize_latencies(v) for k, v in sorted(by_stage.items())}
    run_total = _run_total_sec(man)
    return {
        # 兼容旧字段名：wall_clock = 有效处理时间
        "wall_clock": summarize_latencies(active_samples),
        "active": summarize_latencies(active_samples),
        "queue_wait": summarize_latencies(queue_samples),
        "with_queue": summarize_latencies(with_queue_samples),
        "run_total_sec": run_total,
        "stages": stage_summary,
        "per_drawing": per_drawing,
    }


def _parse_iso(ts: Any) -> Optional[float]:
    if not ts or not isinstance(ts, str):
        return None
    s = ts.strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        from datetime import datetime

        return datetime.fromisoformat(s).timestamp()
    except ValueError:
        return None


def _run_total_sec(man: Dict[str, Any]) -> Optional[float]:
    """整次 Run 墙钟秒数：优先 started_at，否则 created_at → finished_at。"""
    t0 = _parse_iso(man.get("started_at") or man.get("created_at"))
    if t0 is None:
        return None
    t1 = _parse_iso(man.get("finished_at"))
    if t1 is None:
        status = str(man.get("status") or "").upper()
        if status in {"PENDING", "RUNNING"}:
            import time

            t1 = time.time()
        else:
            return None
    return round(max(0.0, t1 - t0), 3)


def classify_failure(exc: BaseException | str) -> str:
    """infra | pipeline。audit_content 不由异常产生。"""
    msg = str(exc).lower()
    infra_hints = (
        "timeout",
        "timed out",
        "429",
        "connection",
        "unreachable",
        "redis",
        "gateway",
        "http 5",
        "http 502",
        "http 503",
        "连续读取任务失败",
        "等待任务",
    )
    for h in infra_hints:
        if h in msg:
            return "infra"
    return "pipeline"
