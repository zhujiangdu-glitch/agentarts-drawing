"""单节点校验镜像：固化 node_check summary，供改代码前后对比（总体 + 按图）。

存储：``{eval_root}/node_check_snapshots/{snap_id}/meta.json`` + ``summary.json``。
镜像不可变（仅允许改 label/note）；删除原 nc_* 不影响已打镜像。
"""

from __future__ import annotations

import json
import re
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe_label(raw: str) -> str:
    s = re.sub(r"\s+", " ", str(raw or "").strip())
    return s[:80] if s else ""


def _as_float(v: Any) -> Optional[float]:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _as_int(v: Any) -> Optional[int]:
    if v is None:
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


# (key, title, path_under_micro_or_special, higher_is_better, unit)
_OVERALL_SPECS: List[Tuple[str, str, str, Optional[bool], str]] = [
    ("micro.exact_rate", "完全正确率", "exact_rate", True, "rate"),
    ("micro.exact_n", "完全正确数", "exact_n", True, "count"),
    ("micro.miss_n", "漏标 miss", "miss_n", False, "count"),
    ("micro.wrong_n", "错标 wrong", "wrong_n", False, "count"),
    ("micro.scored_n", "已评实例", "scored_n", None, "count"),
]


def _trend(bv: Optional[float], cv: Optional[float], higher: Optional[bool]) -> Tuple[Optional[float], str]:
    if bv is None or cv is None:
        return None, "n/a"
    delta = cv - bv
    if abs(delta) < 1e-12:
        return 0.0, "same"
    if higher is True:
        return round(delta, 6), ("improved" if delta > 0 else "regressed")
    if higher is False:
        return round(delta, 6), ("improved" if delta < 0 else "regressed")
    return round(delta, 6), "changed"


def diff_node_check_summaries(
    baseline: Dict[str, Any],
    candidate: Dict[str, Any],
    *,
    baseline_meta: Optional[Dict[str, Any]] = None,
    candidate_meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """对比两份 node_check summary：总体 KPI + 按图 exact/miss/wrong。"""
    b_micro = (baseline or {}).get("micro") or {}
    c_micro = (candidate or {}).get("micro") or {}

    overall_rows: List[Dict[str, Any]] = []
    improved = regressed = same = n_a = 0
    for key, title, path, higher, unit in _OVERALL_SPECS:
        bv = _as_float(b_micro.get(path))
        cv = _as_float(c_micro.get(path))
        delta, trend = _trend(bv, cv, higher)
        if trend == "improved":
            improved += 1
        elif trend == "regressed":
            regressed += 1
        elif trend == "same":
            same += 1
        else:
            n_a += 1
        overall_rows.append(
            {
                "key": key,
                "title": title,
                "unit": unit,
                "higher_is_better": higher,
                "baseline": bv,
                "candidate": cv,
                "delta": delta,
                "trend": trend,
            }
        )

    b_by = {
        str(d.get("drawing_id") or ""): d
        for d in ((baseline or {}).get("drawings") or [])
        if isinstance(d, dict) and d.get("drawing_id")
    }
    c_by = {
        str(d.get("drawing_id") or ""): d
        for d in ((candidate or {}).get("drawings") or [])
        if isinstance(d, dict) and d.get("drawing_id")
    }
    drawing_ids = sorted(set(b_by) | set(c_by))

    drawing_rows: List[Dict[str, Any]] = []
    d_improved = d_regressed = d_same = d_na = 0
    for did in drawing_ids:
        bd = b_by.get(did) or {}
        cd = c_by.get(did) or {}
        b_exact = _as_int(bd.get("exact_n"))
        c_exact = _as_int(cd.get("exact_n"))
        b_miss = _as_int(bd.get("miss_n"))
        c_miss = _as_int(cd.get("miss_n"))
        b_wrong = _as_int(bd.get("wrong_n"))
        c_wrong = _as_int(cd.get("wrong_n"))
        b_scored = _as_int(bd.get("scored_n"))
        c_scored = _as_int(cd.get("scored_n"))
        b_rate = _as_float(bd.get("exact_rate"))
        if b_rate is None and b_exact is not None and b_scored:
            b_rate = b_exact / b_scored
        c_rate = _as_float(cd.get("exact_rate"))
        if c_rate is None and c_exact is not None and c_scored:
            c_rate = c_exact / c_scored
        delta_rate, trend = _trend(b_rate, c_rate, True)
        if trend == "improved":
            d_improved += 1
        elif trend == "regressed":
            d_regressed += 1
        elif trend == "same":
            d_same += 1
        else:
            d_na += 1

        def _d(a: Optional[int], b: Optional[int]) -> Optional[int]:
            if a is None or b is None:
                return None
            return b - a

        drawing_rows.append(
            {
                "drawing_id": did,
                "baseline_status": bd.get("status"),
                "candidate_status": cd.get("status"),
                "baseline": {
                    "exact_n": b_exact,
                    "miss_n": b_miss,
                    "wrong_n": b_wrong,
                    "scored_n": b_scored,
                    "exact_rate": None if b_rate is None else round(b_rate, 6),
                },
                "candidate": {
                    "exact_n": c_exact,
                    "miss_n": c_miss,
                    "wrong_n": c_wrong,
                    "scored_n": c_scored,
                    "exact_rate": None if c_rate is None else round(c_rate, 6),
                },
                "delta": {
                    "exact_n": _d(b_exact, c_exact),
                    "miss_n": _d(b_miss, c_miss),
                    "wrong_n": _d(b_wrong, c_wrong),
                    "scored_n": _d(b_scored, c_scored),
                    "exact_rate": delta_rate,
                },
                "trend": trend,
            }
        )

    # 按 Δ exact_rate 排序：变差优先看
    def _sort_key(row: Dict[str, Any]) -> Tuple[int, float, str]:
        t = row.get("trend")
        rank = 0 if t == "regressed" else (1 if t == "improved" else (2 if t == "same" else 3))
        dr = row.get("delta") or {}
        rate_d = _as_float(dr.get("exact_rate"))
        return (rank, rate_d if rate_d is not None else 0.0, str(row.get("drawing_id") or ""))

    drawing_rows.sort(key=_sort_key)

    b_meta = baseline_meta or {}
    c_meta = candidate_meta or {}
    warnings: List[str] = []
    if b_meta.get("dataset_id") and c_meta.get("dataset_id"):
        if str(b_meta["dataset_id"]) != str(c_meta["dataset_id"]):
            warnings.append("两次对比的数据集不同，指标口径可能不可比")
    if b_meta.get("source_run_id") and c_meta.get("source_run_id"):
        if str(b_meta["source_run_id"]) != str(c_meta["source_run_id"]):
            warnings.append("源 Run 不同，图纸集合可能不一致")

    return {
        "baseline": {
            "kind": b_meta.get("kind") or "summary",
            "id": b_meta.get("id") or "",
            "label": b_meta.get("label") or "",
            "dataset_id": b_meta.get("dataset_id"),
            "source_run_id": b_meta.get("source_run_id"),
            "source_check_id": b_meta.get("source_check_id"),
        },
        "candidate": {
            "kind": c_meta.get("kind") or "summary",
            "id": c_meta.get("id") or "",
            "label": c_meta.get("label") or "",
            "dataset_id": c_meta.get("dataset_id"),
            "source_run_id": c_meta.get("source_run_id"),
            "source_check_id": c_meta.get("source_check_id"),
        },
        "warnings": warnings,
        "summary": {
            "improved": improved,
            "regressed": regressed,
            "same": same,
            "n_a": n_a,
            "rows_n": len(overall_rows),
            "drawings_improved": d_improved,
            "drawings_regressed": d_regressed,
            "drawings_same": d_same,
            "drawings_n_a": d_na,
            "drawings_n": len(drawing_rows),
        },
        "overall_rows": overall_rows,
        "drawing_rows": drawing_rows,
    }


class NodeCheckSnapshotStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _dir(self, snap_id: str) -> Path:
        return self.root / snap_id

    def create(
        self,
        *,
        summary: Dict[str, Any],
        label: str,
        note: str = "",
        source_check_id: str = "",
        source_run_id: str = "",
        source_run_name: str = "",
        dataset_id: str = "",
        duration_sec: Optional[float] = None,
    ) -> Dict[str, Any]:
        lab = _safe_label(label)
        if not lab:
            raise ValueError("镜像标签不能为空")
        if not isinstance(summary, dict) or not summary:
            raise ValueError("校验汇总为空，请等任务完成后再打镜像")
        micro = summary.get("micro") or {}
        snap_id = f"ncs_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        d = self._dir(snap_id)
        d.mkdir(parents=True, exist_ok=False)
        meta = {
            "snap_id": snap_id,
            "label": lab,
            "note": str(note or "").strip()[:500],
            "created_at": _utc_now(),
            "source_check_id": str(source_check_id or ""),
            "source_run_id": str(source_run_id or ""),
            "source_run_name": str(source_run_name or ""),
            "dataset_id": str(dataset_id or ""),
            "kind": summary.get("kind") or "table_tags",
            "duration_sec": duration_sec,
            "exact_rate": micro.get("exact_rate"),
            "exact_n": micro.get("exact_n"),
            "miss_n": micro.get("miss_n"),
            "wrong_n": micro.get("wrong_n"),
            "scored_n": micro.get("scored_n"),
            "drawings_n": len(summary.get("drawings") or []),
        }
        (d / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (d / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return meta

    def list_snapshots(self, *, dataset_id: str = "", limit: int = 100) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        if not self.root.is_dir():
            return items
        for p in sorted(self.root.iterdir(), reverse=True):
            if not p.is_dir() or p.name.startswith("."):
                continue
            meta_path = p / "meta.json"
            if not meta_path.is_file():
                continue
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            if not isinstance(meta, dict):
                continue
            if dataset_id and str(meta.get("dataset_id") or "") != dataset_id:
                continue
            items.append(meta)
            if len(items) >= max(1, int(limit)):
                break
        return items

    def get(self, snap_id: str, *, with_summary: bool = False) -> Dict[str, Any]:
        d = self._dir(snap_id)
        meta_path = d / "meta.json"
        if not meta_path.is_file():
            raise FileNotFoundError(snap_id)
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        out = dict(meta) if isinstance(meta, dict) else {"snap_id": snap_id}
        if with_summary:
            sp = d / "summary.json"
            if not sp.is_file():
                raise FileNotFoundError(f"{snap_id}/summary.json")
            out["summary"] = json.loads(sp.read_text(encoding="utf-8"))
        return out

    def update_meta(
        self, snap_id: str, *, label: Optional[str] = None, note: Optional[str] = None
    ) -> Dict[str, Any]:
        d = self._dir(snap_id)
        meta_path = d / "meta.json"
        if not meta_path.is_file():
            raise FileNotFoundError(snap_id)
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if not isinstance(meta, dict):
            raise ValueError("镜像 meta 损坏")
        if label is not None:
            lab = _safe_label(label)
            if not lab:
                raise ValueError("镜像标签不能为空")
            meta["label"] = lab
        if note is not None:
            meta["note"] = str(note).strip()[:500]
        meta["updated_at"] = _utc_now()
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return meta

    def delete(self, snap_id: str) -> None:
        d = self._dir(snap_id)
        if not d.is_dir():
            raise FileNotFoundError(snap_id)
        shutil.rmtree(d)
