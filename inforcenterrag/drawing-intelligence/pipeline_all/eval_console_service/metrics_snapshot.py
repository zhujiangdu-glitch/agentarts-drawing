"""量化结果镜像（metrics snapshot）：固化 metrics/summary，供改代码前后对比。

存储：``{eval_root}/metrics_snapshots/{snap_id}/meta.json`` + ``summary.json``。
镜像不可变（仅允许改 label/note）；重跑覆盖 Run 不影响已打镜像。
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe_label(raw: str) -> str:
    s = re.sub(r"\s+", " ", str(raw or "").strip())
    return s[:80] if s else ""


# 对比行目录：(key, 分组, 中文名, 取值路径, 越高越好?, 展示单位)
# path 用 "." 分隔；特殊前缀 count: 表示整数计数
_METRIC_SPECS: List[Tuple[str, str, str, str, bool, str]] = [
    ("timing.run_total_sec", "耗时", "全流程耗时", "timing.run_total_sec", False, "sec"),
    ("gt_a.recall", "版面", "版面 · 查全率", "gt_a.micro.recall", True, "rate"),
    ("gt_a.precision", "版面", "版面 · 查准率", "gt_a.micro.precision", True, "rate"),
    ("gt_a.table_miss", "版面", "版面 · 表格漏检率", "gt_a.table.miss_rate", False, "rate"),
    ("gt_t.exact", "语义", "语义 · 完全正确", "gt_t.micro.exact_rate", True, "rate"),
    ("gt_t.none_correct", "语义", "语义 · 完全没选对", "gt_t.micro.none_correct_rate", False, "rate"),
    ("gt_t.partial", "语义", "语义 · 少选或多选", "gt_t.micro.partial_rate", False, "rate"),
    ("gt_e.f1", "字段", "字段 · F1（行）", "gt_e.micro.f1", True, "rate"),
    ("gt_e.precision", "字段", "字段 · Precision（行）", "gt_e.micro.precision", True, "rate"),
    ("gt_e.recall", "字段", "字段 · Recall（行）", "gt_e.micro.recall", True, "rate"),
    ("gt_e.cell_f1", "字段", "字段 · F1（格）", "gt_e.micro.cell.f1", True, "rate"),
    ("gt_e.title_block.f1", "字段", "字段 · 标题栏 F1", "gt_e.by_area.title_block.f1", True, "rate"),
    ("gt_e.bom.f1", "字段", "字段 · 明细栏 F1", "gt_e.by_area.bom.f1", True, "rate"),
    ("gt_e.revisions.f1", "字段", "字段 · 变更栏 F1", "gt_e.by_area.revisions.f1", True, "rate"),
    ("gt_e.additional_block.f1", "字段", "字段 · 附加栏 F1", "gt_e.by_area.additional_block.f1", True, "rate"),
    ("gt_e.technical_requirements.f1", "字段", "字段 · 技术要求 F1", "gt_e.by_area.technical_requirements.f1", True, "rate"),
    ("slots.n", "审核判断", "审核判断 · 总次数", "audit_slots.slots_n", None, "count"),
    ("slots.audited", "审核判断", "审核判断 · 送审数", "audit_slots.audited_n", None, "count"),
    ("slots.skip", "审核判断", "审核判断 · 跳过数", "audit_slots.skip_n", None, "count"),
    ("slots.audited_rate", "审核判断", "审核判断 · 送审率", "audit_slots.audited_rate", None, "rate"),
    ("gt_c.text", "审核对错", "审核对错 · 文本规则", "gt_c.text.rate", True, "rate"),
    ("gt_c.ann", "审核对错", "审核对错 · 标注规则", "gt_c.annotation.rate", True, "rate"),
    ("oracle.missing", "审核节点", "审核节点 · 缺/漏审", "gt_c_oracle.missing_n", False, "count"),
    ("oracle.extra", "审核节点", "审核节点 · 多/多审", "gt_c_oracle.extra_n", False, "count"),
    ("oracle.skip_ok", "审核节点", "审核节点 · 该跳过", "gt_c_oracle.skip_ok_n", None, "count"),
    ("oracle.wrong", "审核节点", "审核节点 · 错", "gt_c_oracle.content_wrong_n", False, "count"),
    ("oracle.ok", "审核节点", "审核节点 · 内容对", "gt_c_oracle.content_ok_n", True, "count"),
]


def _dig(obj: Any, path: str) -> Any:
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def _as_float(v: Any) -> Optional[float]:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def extract_metric_rows(summary: Dict[str, Any]) -> List[Dict[str, Any]]:
    """从 metrics/summary 抽出可对比扁平行。"""
    rows: List[Dict[str, Any]] = []
    for key, group, title, path, higher_better, unit in _METRIC_SPECS:
        raw = _dig(summary, path)
        if raw is None:
            continue
        val = _as_float(raw)
        if val is None:
            continue
        rows.append(
            {
                "key": key,
                "group": group,
                "title": title,
                "value": val,
                "higher_is_better": higher_better,
                "unit": unit,
            }
        )
    return rows


def diff_summaries(
    baseline: Dict[str, Any],
    candidate: Dict[str, Any],
    *,
    baseline_meta: Optional[Dict[str, Any]] = None,
    candidate_meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """对比两份 metrics/summary，产出 Δ 行。"""
    b_rows = {r["key"]: r for r in extract_metric_rows(baseline or {})}
    c_rows = {r["key"]: r for r in extract_metric_rows(candidate or {})}
    keys = list(dict.fromkeys([*{*b_rows, *c_rows}]))
    # 保持目录顺序
    order = [k for k, *_ in _METRIC_SPECS]
    keys = [k for k in order if k in keys] + [k for k in keys if k not in order]

    out_rows: List[Dict[str, Any]] = []
    improved = regressed = same = n_a = 0
    for key in keys:
        br = b_rows.get(key) or {}
        cr = c_rows.get(key) or {}
        bv = br.get("value")
        cv = cr.get("value")
        higher = br.get("higher_is_better")
        if higher is None:
            higher = cr.get("higher_is_better")
        unit = br.get("unit") or cr.get("unit") or "rate"
        title = br.get("title") or cr.get("title") or key
        group = br.get("group") or cr.get("group") or ""

        delta = None
        trend = "n/a"
        if bv is None and cv is None:
            trend = "n/a"
            n_a += 1
        elif bv is None or cv is None:
            trend = "n/a"
            n_a += 1
            delta = None if bv is None or cv is None else (cv - bv)
        else:
            delta = cv - bv
            if abs(delta) < 1e-12:
                trend = "same"
                same += 1
            elif higher is True:
                if delta > 0:
                    trend = "improved"
                    improved += 1
                else:
                    trend = "regressed"
                    regressed += 1
            elif higher is False:
                if delta < 0:
                    trend = "improved"
                    improved += 1
                else:
                    trend = "regressed"
                    regressed += 1
            else:
                trend = "changed" if abs(delta) > 1e-12 else "same"
                if trend == "same":
                    same += 1
                else:
                    n_a += 1

        out_rows.append(
            {
                "key": key,
                "group": group,
                "title": title,
                "unit": unit,
                "higher_is_better": higher,
                "baseline": bv,
                "candidate": cv,
                "delta": None if delta is None else round(delta, 6),
                "trend": trend,
            }
        )

    b_meta = baseline_meta or {}
    c_meta = candidate_meta or {}
    warnings: List[str] = []
    if b_meta.get("dataset_id") and c_meta.get("dataset_id"):
        if str(b_meta["dataset_id"]) != str(c_meta["dataset_id"]):
            warnings.append("两次对比的数据集不同，指标口径可能不可比")
    if b_meta.get("audit_source") and c_meta.get("audit_source"):
        if str(b_meta["audit_source"]) != str(c_meta["audit_source"]):
            warnings.append("送审模式不同（推理 / 文本真值送审 / 标注真值送审），请谨慎解读")

    return {
        "baseline": {
            "kind": b_meta.get("kind") or "summary",
            "id": b_meta.get("id") or "",
            "label": b_meta.get("label") or "",
            "dataset_id": b_meta.get("dataset_id"),
            "audit_source": b_meta.get("audit_source"),
            "run_id": b_meta.get("run_id"),
        },
        "candidate": {
            "kind": c_meta.get("kind") or "summary",
            "id": c_meta.get("id") or "",
            "label": c_meta.get("label") or "",
            "dataset_id": c_meta.get("dataset_id"),
            "audit_source": c_meta.get("audit_source"),
            "run_id": c_meta.get("run_id"),
        },
        "warnings": warnings,
        "summary": {
            "improved": improved,
            "regressed": regressed,
            "same": same,
            "n_a": n_a,
            "rows_n": len(out_rows),
        },
        "rows": out_rows,
    }


class MetricsSnapshotStore:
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
        run_id: str = "",
        run_name: str = "",
        dataset_id: str = "",
        package_ids: Optional[List[str]] = None,
        package_names: Optional[List[str]] = None,
        audit_source: str = "pred",
    ) -> Dict[str, Any]:
        lab = _safe_label(label)
        if not lab:
            raise ValueError("镜像标签不能为空")
        if not isinstance(summary, dict) or not summary:
            raise ValueError("量化汇总为空，请先在 D 页刷新结果")
        snap_id = f"ms_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        d = self._dir(snap_id)
        d.mkdir(parents=True, exist_ok=False)
        meta = {
            "snap_id": snap_id,
            "label": lab,
            "note": str(note or "").strip()[:500],
            "created_at": _utc_now(),
            "run_id": str(run_id or summary.get("run_id") or ""),
            "run_name": str(run_name or summary.get("name") or ""),
            "dataset_id": str(dataset_id or summary.get("dataset_id") or ""),
            "package_ids": list(package_ids or summary.get("package_ids") or []),
            "package_names": list(package_names or summary.get("package_names") or []),
            "audit_source": str(audit_source or summary.get("audit_source") or "pred"),
            "status": summary.get("status"),
            "drawings_total": ((summary.get("coverage") or {}).get("drawings_total")),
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

    def update_meta(self, snap_id: str, *, label: Optional[str] = None, note: Optional[str] = None) -> Dict[str, Any]:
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
        import shutil

        shutil.rmtree(d)
