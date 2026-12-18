"""单节点校验（旁路）：不改写 Run stages，结果落盘 eval_root/node_checks/。"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Set

from eval_console_service.gt_text import (
    TABLE_TAG_OPTIONS,
    TEXT_AREA_KEYS,
    build_table_tag_editor_rows,
    iter_gt_a_text_crops,
    normalize_gt_e_payload,
    score_gt_e_areas,
    score_table_tags_from_editor_rows,
)
from eval_console_service.gateway_client import GatewayClient
from eval_console_service.datasets import DatasetStore

logger = logging.getLogger(__name__)


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(ts: Any) -> Optional[datetime]:
    s = str(ts or "").strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def _duration_sec_between(t0: Any, t1: Any) -> Optional[float]:
    a, b = _parse_iso(t0), _parse_iso(t1)
    if not a or not b:
        return None
    return round(max(0.0, (b - a).total_seconds()), 3)


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _find_stage_image(stage_dir: Path) -> Optional[Path]:
    for sub in ("inputs", "symbols", "layout"):
        d = stage_dir / sub
        if not d.is_dir():
            continue
        for pat in ("*.png", "*.jpg", "*.jpeg", "*.webp"):
            for p in sorted(d.glob(pat)):
                if p.is_file() and "viz" not in p.name.lower() and "yolo" not in p.name.lower():
                    return p
    return None


def _image_wh(path: Path) -> Tuple[float, float]:
    try:
        from PIL import Image

        with Image.open(path) as im:
            return float(im.size[0]), float(im.size[1])
    except Exception:
        return 0.0, 0.0


def _coerce_wh(val: Any) -> Optional[Tuple[float, float]]:
    """接受 [w,h] / (w,h) / {width,height}。"""
    if isinstance(val, (list, tuple)) and len(val) >= 2 and val[0] and val[1]:
        return float(val[0]), float(val[1])
    if isinstance(val, dict):
        w, h = val.get("width"), val.get("height")
        if w and h:
            return float(w), float(h)
    return None


def _scale_bbox(bb: Sequence[Any], src: Tuple[float, float], dst: Tuple[float, float]) -> List[float]:
    if not bb or len(bb) < 4:
        return []
    if src[0] <= 0 or src[1] <= 0 or dst[0] <= 0 or dst[1] <= 0:
        return [float(x) for x in bb[:4]]
    if abs(src[0] - dst[0]) < 1e-3 and abs(src[1] - dst[1]) < 1e-3:
        return [float(x) for x in bb[:4]]
    sx, sy = dst[0] / src[0], dst[1] / src[1]
    return [float(bb[0]) * sx, float(bb[1]) * sy, float(bb[2]) * sx, float(bb[3]) * sy]


def _verdict_of(inst: Optional[Dict[str, Any]]) -> str:
    if not isinstance(inst, dict):
        return "skip"
    if inst.get("exact"):
        return "exact"
    if inst.get("miss"):
        return "miss"
    if inst.get("wrong"):
        return "wrong"
    if inst.get("partial") or inst.get("none_correct"):
        return "wrong"
    return "skip"


def _score_with_aliases(raw_score: Dict[str, Any]) -> Dict[str, Any]:
    """统一 score 字段别名（与量化页 gt_t.micro 对齐）。"""
    scored = int(raw_score.get("scored_crop_n") or raw_score.get("scored_n") or 0)
    exact_n = int(raw_score.get("exact_crop_n") or raw_score.get("exact_n") or 0)
    none_n = int(raw_score.get("none_correct_n") or 0)
    partial_n = int(raw_score.get("partial_n") or 0)
    return {
        **raw_score,
        "exact_n": exact_n,
        "miss_n": int(raw_score.get("miss_crop_n") or raw_score.get("miss_n") or 0),
        "wrong_n": int(raw_score.get("wrong_crop_n") or raw_score.get("wrong_n") or 0),
        "scored_n": scored,
        "none_correct_n": none_n,
        "partial_n": partial_n,
        "exact_rate": raw_score.get("exact_crop_rate")
        if raw_score.get("exact_crop_rate") is not None
        else ((exact_n / scored) if scored else None),
        "none_correct_rate": raw_score.get("none_correct_rate")
        if raw_score.get("none_correct_rate") is not None
        else ((none_n / scored) if scored else None),
        "partial_rate": raw_score.get("partial_rate")
        if raw_score.get("partial_rate") is not None
        else ((partial_n / scored) if scored else None),
    }


def _drawing_result_from_score(
    *,
    drawing_id: str,
    status: str,
    score: Dict[str, Any],
    retag_mode: Any = None,
    crop_source: Any = None,
    fewshot_enabled: Any = None,
    fewshot_n: Any = None,
    error: str = "",
) -> Dict[str, Any]:
    return {
        "drawing_id": drawing_id,
        "status": status,
        "error": error or "",
        "exact_n": score.get("exact_n"),
        "miss_n": score.get("miss_n"),
        "wrong_n": score.get("wrong_n"),
        "scored_n": score.get("scored_n"),
        "none_correct_n": score.get("none_correct_n"),
        "partial_n": score.get("partial_n"),
        "exact_rate": score.get("exact_rate"),
        "none_correct_rate": score.get("none_correct_rate"),
        "partial_rate": score.get("partial_rate"),
        "retag_mode": retag_mode,
        "crop_source": crop_source,
        "fewshot_enabled": fewshot_enabled,
        "fewshot_n": fewshot_n,
    }


def _drawing_row_tag_buckets(row: Dict[str, Any]) -> Dict[str, bool]:
    """图级判定桶（与前端筛选一致）：完全正确 = 整图全 exact。"""
    scored = int(row.get("scored_n") or 0)
    exact = int(row.get("exact_n") or 0)
    none_n = row.get("none_correct_n")
    partial_n = row.get("partial_n")
    if none_n is None and partial_n is None:
        none_n = int(row.get("wrong_n") or 0)
        partial_n = int(row.get("miss_n") or 0)
    else:
        none_n = int(none_n or 0)
        partial_n = int(partial_n or 0)
    fully = scored > 0 and exact == scored and none_n == 0 and partial_n == 0
    partial = partial_n > 0
    none_correct = none_n > 0
    return {
        "exact": fully,
        "partial": partial,
        "none_correct": none_correct,
        "unscored": not fully and not partial and not none_correct,
    }


def _text_fields_f1_tier(row: Dict[str, Any]) -> str:
    """结构化整图 F1 分档，与前端 NC_FIELDS_TIER_KEYS 一致。"""
    f = row.get("f1")
    try:
        fv = float(f) if f is not None else None
    except (TypeError, ValueError):
        fv = None
    if fv is None:
        # 空抽/全漏检常无 f1：归入 60 以下，便于重跑
        p, r = row.get("precision"), row.get("recall")
        try:
            pv = float(p) if p is not None else None
            rv = float(r) if r is not None else None
        except (TypeError, ValueError):
            pv = rv = None
        if pv is not None and rv is not None and (pv + rv) > 0:
            fv = (2 * pv * rv) / (pv + rv)
        else:
            return "flt60"
    if fv >= 0.999999:
        return "f100"
    if fv >= 0.90:
        return "f90"
    if fv >= 0.60:
        return "f60"
    return "flt60"


def _aggregate_tag_micro(per_drawing: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """汇总与量化页语义标签确认一致的互斥三分 + 粗类 miss/wrong。"""
    exact_sum = miss_sum = wrong_sum = scored_sum = 0
    none_sum = partial_sum = 0
    drawings_with_gt = 0
    for r in per_drawing:
        if not isinstance(r, dict):
            continue
        scored = int(r.get("scored_n") or 0)
        exact_sum += int(r.get("exact_n") or 0)
        miss_sum += int(r.get("miss_n") or 0)
        wrong_sum += int(r.get("wrong_n") or 0)
        none_sum += int(r.get("none_correct_n") or 0)
        partial_sum += int(r.get("partial_n") or 0)
        scored_sum += scored
        if scored > 0:
            drawings_with_gt += 1
    return {
        "scored_n": scored_sum,
        "exact_n": exact_sum,
        "miss_n": miss_sum,
        "wrong_n": wrong_sum,
        "none_correct_n": none_sum,
        "partial_n": partial_sum,
        "exact_rate": (exact_sum / scored_sum) if scored_sum else None,
        "none_correct_rate": (none_sum / scored_sum) if scored_sum else None,
        "partial_rate": (partial_sum / scored_sum) if scored_sum else None,
        "drawings_with_gt_n": drawings_with_gt,
        "note": "完全正确 / 完全没选对 / 少选或多选互斥，与量化页语义标签确认口径一致",
    }


def _prf_rates(tp: int, fp: int, fn: int) -> Dict[str, Optional[float]]:
    precision = (tp / (tp + fp)) if (tp + fp) else None
    recall = (tp / (tp + fn)) if (tp + fn) else None
    if precision is None or recall is None:
        f1 = None
    elif precision + recall == 0:
        f1 = 0.0
    else:
        f1 = 2 * precision * recall / (precision + recall)
    return {"precision": precision, "recall": recall, "f1": f1}


def _aggregate_fields_micro(per_drawing: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """结构化节点：字段/行级 micro P/R（与量化页 GT-E 口径一致），并聚合格子级/明细·变更表头指标。"""
    tp = fp = fn = wrong = 0
    cell_tp = cell_fp = cell_fn = 0
    hdr_tp = hdr_fp = hdr_fn = 0
    drawings_with_gt = 0
    by_area_acc: Dict[str, Dict[str, int]] = {
        k: {
            "tp": 0,
            "fp": 0,
            "fn": 0,
            "wrong_n": 0,
            "cell_tp": 0,
            "cell_fp": 0,
            "cell_fn": 0,
            "hdr_tp": 0,
            "hdr_fp": 0,
            "hdr_fn": 0,
        }
        for k in TEXT_AREA_KEYS
    }
    for r in per_drawing:
        if not isinstance(r, dict):
            continue
        if not r.get("has_gt"):
            continue
        drawings_with_gt += 1
        tp += int(r.get("tp") or 0)
        fp += int(r.get("fp") or 0)
        fn += int(r.get("fn") or 0)
        wrong += int(r.get("wrong_n") or 0)
        cell = r.get("cell") or {}
        if isinstance(cell, dict):
            cell_tp += int(cell.get("tp") or 0)
            cell_fp += int(cell.get("fp") or 0)
            cell_fn += int(cell.get("fn") or 0)
        hdr = r.get("header") or {}
        if isinstance(hdr, dict):
            hdr_tp += int(hdr.get("tp") or 0)
            hdr_fp += int(hdr.get("fp") or 0)
            hdr_fn += int(hdr.get("fn") or 0)
        ba = r.get("by_area") or {}
        if isinstance(ba, dict):
            for k in TEXT_AREA_KEYS:
                b = ba.get(k) or {}
                if not isinstance(b, dict):
                    continue
                acc = by_area_acc[k]
                acc["tp"] += int(b.get("tp") or 0)
                acc["fp"] += int(b.get("fp") or 0)
                acc["fn"] += int(b.get("fn") or 0)
                acc["wrong_n"] += int(b.get("wrong_n") or 0)
                cb = b.get("cell") or {}
                if isinstance(cb, dict):
                    acc["cell_tp"] += int(cb.get("tp") or 0)
                    acc["cell_fp"] += int(cb.get("fp") or 0)
                    acc["cell_fn"] += int(cb.get("fn") or 0)
                hb = b.get("header") or {}
                if isinstance(hb, dict):
                    acc["hdr_tp"] += int(hb.get("tp") or 0)
                    acc["hdr_fp"] += int(hb.get("fp") or 0)
                    acc["hdr_fn"] += int(hb.get("fn") or 0)
    rates = _prf_rates(tp, fp, fn)
    cell_rates = _prf_rates(cell_tp, cell_fp, cell_fn)
    hdr_rates = _prf_rates(hdr_tp, hdr_fp, hdr_fn)
    by_area_out: Dict[str, Any] = {}
    for k, acc in by_area_acc.items():
        row = {
            "tp": acc["tp"],
            "fp": acc["fp"],
            "fn": acc["fn"],
            "wrong_n": acc["wrong_n"],
            **_prf_rates(acc["tp"], acc["fp"], acc["fn"]),
        }
        # 技术要求无格子级；其它区域附 cell
        if k != "technical_requirements":
            crow = {
                "tp": acc["cell_tp"],
                "fp": acc["cell_fp"],
                "fn": acc["cell_fn"],
                "unit": "cell",
                **_prf_rates(acc["cell_tp"], acc["cell_fp"], acc["cell_fn"]),
            }
            row["cell"] = crow
        if k in ("bom", "revisions"):
            # 始终附 header 块（可全 0），便于 UI 展示；不计入区域主 F1 / 整图 micro
            row["header"] = {
                "tp": acc["hdr_tp"],
                "fp": acc["hdr_fp"],
                "fn": acc["hdr_fn"],
                "unit": "header_name",
                **_prf_rates(acc["hdr_tp"], acc["hdr_fp"], acc["hdr_fn"]),
            }
        by_area_out[k] = row
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "wrong_n": wrong,
        "precision": rates["precision"],
        "recall": rates["recall"],
        "f1": rates["f1"],
        "cell": {
            "tp": cell_tp,
            "fp": cell_fp,
            "fn": cell_fn,
            "unit": "cell",
            **cell_rates,
        },
        "header": {
            "tp": hdr_tp,
            "fp": hdr_fp,
            "fn": hdr_fn,
            "unit": "header_name",
            "scope": "bom+revisions",
            **hdr_rates,
        },
        "by_area": by_area_out,
        "drawings_with_gt_n": drawings_with_gt,
        "unit": "field_or_row",
        "note": "GT-A 切片 + GT-T 标签 → OCR/Stage4b，再与 GT-E 比字段/行级 P/R；附格子级 cell 与明细/变更表头 header（不计入主 F1）",
    }


def _fields_drawing_row_from_score(
    *,
    drawing_id: str,
    status: str,
    score: Dict[str, Any],
    error: str = "",
) -> Dict[str, Any]:
    """summary.drawings 行：只留聚合指标；完整 by_area（含 tokens）在 score.json。"""
    by_area_slim = {}
    for k, b in (score.get("by_area") or {}).items():
        if not isinstance(b, dict):
            continue
        slim: Dict[str, Any] = {
            "tp": int(b.get("tp") or 0),
            "fp": int(b.get("fp") or 0),
            "fn": int(b.get("fn") or 0),
            "precision": b.get("precision"),
            "recall": b.get("recall"),
            "f1": b.get("f1"),
            "wrong_n": int(b.get("wrong_n") or 0),
        }
        cell = b.get("cell")
        if isinstance(cell, dict):
            slim["cell"] = {
                "tp": int(cell.get("tp") or 0),
                "fp": int(cell.get("fp") or 0),
                "fn": int(cell.get("fn") or 0),
                "precision": cell.get("precision"),
                "recall": cell.get("recall"),
                "f1": cell.get("f1"),
                "unit": "cell",
            }
        header = b.get("header")
        if isinstance(header, dict):
            slim["header"] = {
                "tp": int(header.get("tp") or 0),
                "fp": int(header.get("fp") or 0),
                "fn": int(header.get("fn") or 0),
                "precision": header.get("precision"),
                "recall": header.get("recall"),
                "f1": header.get("f1"),
                "unit": "header_name",
            }
        by_area_slim[str(k)] = slim
    cell = score.get("cell") if isinstance(score.get("cell"), dict) else None
    header_top = score.get("header") if isinstance(score.get("header"), dict) else None
    row: Dict[str, Any] = {
        "drawing_id": drawing_id,
        "status": status,
        "error": error or "",
        "has_gt": status == "DONE",
        "tp": int(score.get("tp") or 0),
        "fp": int(score.get("fp") or 0),
        "fn": int(score.get("fn") or 0),
        "precision": score.get("precision"),
        "recall": score.get("recall"),
        "f1": score.get("f1"),
        "wrong_n": int(score.get("wrong_n") or 0),
        "by_area": by_area_slim,
        "crop_source": "gt_a",
        "extract_mode": "gt_a_gt_t",
    }
    if cell:
        row["cell"] = {
            "tp": int(cell.get("tp") or 0),
            "fp": int(cell.get("fp") or 0),
            "fn": int(cell.get("fn") or 0),
            "precision": cell.get("precision"),
            "recall": cell.get("recall"),
            "f1": cell.get("f1"),
            "unit": "cell",
        }
    if header_top:
        row["header"] = {
            "tp": int(header_top.get("tp") or 0),
            "fp": int(header_top.get("fp") or 0),
            "fn": int(header_top.get("fn") or 0),
            "precision": header_top.get("precision"),
            "recall": header_top.get("recall"),
            "f1": header_top.get("f1"),
            "unit": "header_name",
            "scope": "revisions",
        }
    return row


def _write_fields_score(path: Path, score: Dict[str, Any]) -> None:
    """落盘完整 score（含 by_area.pred/gt_tokens、verdicts），供右侧着色展示。"""
    out = dict(score)
    out.setdefault("gt_source", "saved")
    out.setdefault("unit", "field_or_row")
    _write_json(path, out)


def _tags_by_crop_from_gt_t(page_dir: Path, gt_t: Dict[str, Any]) -> Dict[str, List[str]]:
    """GT-T（gt_crop_id）→ stage2 crop_id 的 tags_by_crop。"""
    by_gid: Dict[str, List[str]] = {}
    for c in gt_t.get("crops") or []:
        if not isinstance(c, dict):
            continue
        gid = str(c.get("gt_crop_id") or "").strip()
        if not gid:
            continue
        tags = c.get("tags") or []
        by_gid[gid] = [str(x) for x in tags] if isinstance(tags, list) else []

    out: Dict[str, List[str]] = {}
    stage2 = Path(page_dir) / "stage2_crops"
    if not stage2.is_dir():
        return out
    for meta_path in sorted(stage2.glob("*_meta.json")):
        meta = _read_json(meta_path) or {}
        cid = str(meta.get("crop_id") or "").strip()
        if not cid:
            continue
        gid = str(meta.get("gt_crop_id") or "").strip()
        if gid and gid in by_gid:
            out[cid] = list(by_gid[gid])
        else:
            tags = meta.get("tags") or []
            out[cid] = [str(x) for x in tags] if isinstance(tags, list) else []
    return out


def _pred_page_size(
    retag: Dict[str, Any],
    coord_meta: Optional[Dict[str, Any]],
) -> Optional[Tuple[float, float]]:
    """pred crop 坐标系（通常为 text_coord 页图），用于把 GT-A 框缩放到同一空间再 IoU。

    仅使用显式 page 尺寸；无则返回 None（不做缩放，避免误缩）。
    """
    for c in retag.get("crops") or []:
        if not isinstance(c, dict):
            continue
        pw, ph = c.get("page_width"), c.get("page_height")
        if pw and ph:
            return float(pw), float(ph)
    ps = (coord_meta or {}).get("page_size") or {}
    if ps.get("width") and ps.get("height"):
        return float(ps["width"]), float(ps["height"])
    return None


def resolve_node_check_drawing_timeout(default: float = 360.0) -> float:
    """单图最长等待（秒）。超时后标 FAILED 并强制收尾，避免卡在最后一张。"""
    env = str(os.environ.get("NODE_CHECK_DRAWING_TIMEOUT_SEC") or "").strip()
    if env:
        try:
            v = float(env)
            if v > 0:
                return v
        except ValueError:
            pass
    try:
        ev_yaml = Path(__file__).resolve().parents[1] / "config" / "eval-console.yaml"
        if ev_yaml.is_file():
            import yaml

            raw = yaml.safe_load(ev_yaml.read_text(encoding="utf-8")) or {}
            nc = raw.get("node_checks") or {}
            v = float(nc.get("drawing_timeout_sec") or 0)
            if v > 0:
                return v
    except Exception:
        pass
    return float(default)


def resolve_node_check_concurrency(default: int = 4) -> int:
    """并发图纸数：环境变量 > eval 配置注入 > 对齐 text-extract worker_processes。"""
    env = str(os.environ.get("NODE_CHECK_CONCURRENCY") or "").strip()
    if env.isdigit() and int(env) > 0:
        return int(env)
    # 尝试读 text-extract.yaml queue.worker_processes
    try:
        te_yaml = Path(__file__).resolve().parents[1] / "config" / "text-extract.yaml"
        if te_yaml.is_file():
            import yaml

            raw = yaml.safe_load(te_yaml.read_text(encoding="utf-8")) or {}
            q = raw.get("queue") or {}
            n = int(q.get("worker_processes") or 0)
            if n > 0:
                return n
    except Exception:
        pass
    return max(1, int(default))


def resolve_text_fields_concurrency(default: int = 1) -> int:
    """结构化节点并发：优先环境变量；否则对齐 text-extract worker_processes（ARQ 多进程）。"""
    env = str(os.environ.get("NODE_CHECK_TEXT_FIELDS_CONCURRENCY") or "").strip()
    if env.isdigit() and int(env) > 0:
        return int(env)
    # 入队后由 Worker 并行；评测台并发 ≈ worker 数即可吃满
    try:
        te_yaml = Path(__file__).resolve().parents[1] / "config" / "text-extract.yaml"
        if te_yaml.is_file():
            import yaml

            raw = yaml.safe_load(te_yaml.read_text(encoding="utf-8")) or {}
            q = raw.get("queue") or {}
            n = int(q.get("worker_processes") or 0)
            if n > 0:
                return n
    except Exception:
        pass
    # 回退：与打标节点并发一致
    try:
        return max(1, resolve_node_check_concurrency(default))
    except Exception:
        return max(1, int(default))


def _load_coord_meta_from_run(run_dir: Path, drawing_id: str) -> Optional[Dict[str, Any]]:
    layout = run_dir / "drawings" / drawing_id / "stages" / "layout"
    for name in ("coord_meta.json", "coord_meta"):
        p = layout / name if name.endswith(".json") else None
        if p and p.is_file():
            return _read_json(p)
    # prefer any json with crops
    if layout.is_dir():
        for p in sorted(layout.glob("*.json")):
            doc = _read_json(p)
            if doc and (doc.get("crops") or doc.get("crop_tags")):
                return doc
    return None


def _pred_rows_from_retag(
    retag: Dict[str, Any],
    coord_meta: Optional[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """把 table-tag 返回的 tags 做成 score 用的 pred_rows（含 bbox）。"""
    tags_map = {
        str(k): [str(x) for x in (v or [])]
        for k, v in (retag.get("tags_by_crop") or {}).items()
    }
    rows: List[Dict[str, Any]] = []
    # 优先用返回的 crops（含 page_xyxy）
    for c in retag.get("crops") or []:
        if not isinstance(c, dict):
            continue
        cid = str(c.get("crop_id") or "")
        if not cid:
            continue
        xy = c.get("page_xyxy") or c.get("source_xyxy") or c.get("bbox")
        if not xy or len(xy) < 4:
            continue
        tags = tags_map.get(cid) or [str(x) for x in (c.get("tags") or [])]
        rt = str(c.get("region_type") or "table")
        rows.append(
            {
                "id": cid,
                "label": cid,
                "region_type": rt,
                "tags": tags,
                "bbox": [float(x) for x in xy[:4]],
                "kind": "table_tag",
                "fixed_tag": rt == "note",
            }
        )
    if rows:
        return rows
    # 回退：coord_meta.crops + tags_map
    for crop in (coord_meta or {}).get("crops") or []:
        if not isinstance(crop, dict):
            continue
        cid = str(crop.get("crop_id") or "")
        rt = str(crop.get("region_type") or crop.get("class_name") or "").lower()
        if rt not in ("table", "note") or not cid:
            continue
        xy = crop.get("page_xyxy") or crop.get("source_xyxy")
        if not xy or len(xy) < 4:
            continue
        tags = tags_map.get(cid) or [str(x) for x in (crop.get("tags") or [])]
        rows.append(
            {
                "id": cid,
                "label": cid,
                "region_type": rt,
                "tags": tags,
                "bbox": [float(x) for x in xy[:4]],
                "kind": "table_tag",
                "fixed_tag": rt == "note",
            }
        )
    return rows


def _retag_from_coord_meta(coord_meta: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """job/text_coord 已清理时：用 Run 落盘的 coord_meta.crops.tags 作为 pred（非实时 VLM）。"""
    tags_by_crop: Dict[str, List[str]] = {}
    crops_out: List[Dict[str, Any]] = []
    ps = (coord_meta or {}).get("page_size") or {}
    for crop in (coord_meta or {}).get("crops") or []:
        if not isinstance(crop, dict):
            continue
        cid = str(crop.get("crop_id") or "")
        rt = str(crop.get("region_type") or crop.get("class_name") or "").lower()
        if not cid or rt not in ("table", "note"):
            continue
        tags = [str(x) for x in (crop.get("tags") or [])]
        if rt == "note" and not tags:
            tags = ["technical_requirements"]
        tags_by_crop[cid] = tags
        entry = dict(crop)
        entry["tags"] = tags
        entry["region_type"] = rt
        crops_out.append(entry)
    return {
        "status": "done",
        "tags_by_crop": tags_by_crop,
        "crops": crops_out,
        "fewshot_enabled": None,
        "fewshot_n": None,
        "wall_sec": 0,
        "retag_mode": "coord_meta_fallback",
        "page_size": {
            "width": float(ps.get("width") or 0) or None,
            "height": float(ps.get("height") or 0) or None,
        },
    }


def _resolve_text_coord_dirs(run_dir: Path, drawing_id: str) -> List[Path]:
    """从 Run stages/meta 快照解析仍存在的 text_coord 目录。"""
    from eval_console_service.runs import _find_text_coord_page_dirs

    stage_dir = run_dir / "drawings" / drawing_id / "stages"
    return _find_text_coord_page_dirs(stage_dir) if stage_dir.is_dir() else []


def _materialize_gt_a_stage2(
    *,
    image_path: Path,
    gt_a: Dict[str, Any],
    out_root: Path,
) -> Path:
    """按 GT-A table/note 框切图，写成 text-extract 可消费的 stage2_crops 目录。

    返回 page_dir（含 stage2_crops），供 ``table_tag_dir`` 调用。
    """
    from PIL import Image

    crops = iter_gt_a_text_crops(gt_a)
    if not crops:
        raise ValueError("GT-A 无 table/note 框，无法物化切片")
    if not image_path.is_file():
        raise FileNotFoundError(f"源图不存在: {image_path}")

    page_dir = out_root / "page_001"
    stage2 = page_dir / "stage2_crops"
    if stage2.is_dir():
        shutil.rmtree(stage2)
    stage2.mkdir(parents=True, exist_ok=True)

    with Image.open(image_path) as im:
        im = im.convert("RGB")
        pw, ph = float(im.size[0]), float(im.size[1])
        table_i = note_i = 0
        for c in crops:
            bb = c.get("bbox") or []
            if len(bb) < 4:
                continue
            x1 = max(0, int(float(bb[0])))
            y1 = max(0, int(float(bb[1])))
            x2 = min(int(im.size[0]), int(float(bb[2])))
            y2 = min(int(im.size[1]), int(float(bb[3])))
            if x2 <= x1 or y2 <= y1:
                continue
            rt = str(c.get("region_type") or "table")
            if rt == "note":
                cid = f"note_{note_i:02d}"
                note_i += 1
            else:
                cid = f"table_{table_i:02d}"
                table_i += 1
            # 保留 gt_crop_id 便于调试；VLM 侧用 crop_id
            crop_name = f"{cid}.png"
            crop_im = im.crop((x1, y1, x2, y2))
            crop_im.save(stage2 / crop_name)
            meta = {
                "crop_id": cid,
                "gt_crop_id": c.get("gt_crop_id"),
                "region_type": rt,
                "class_name": rt,
                "confidence": 1.0,
                "page_xyxy": [float(x1), float(y1), float(x2), float(y2)],
                "source_xyxy": [float(x1), float(y1), float(x2), float(y2)],
                "crop_width": x2 - x1,
                "crop_height": y2 - y1,
                "page_width": pw,
                "page_height": ph,
                "crop_path": crop_name,
                "tags": [],
                "ocr_skipped": True,
                "extract_skipped": True,
                "use_dual_panel": False,
                "vlm_image": "crop",
                "crop_source": "gt_a",
            }
            (stage2 / f"{cid}_meta.json").write_text(
                json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
            )

    if not list(stage2.glob("*_meta.json")):
        raise ValueError("GT-A 切片物化失败：无有效裁片")
    return page_dir


def _pick_gateway_job_id(drawing_entry: Dict[str, Any], run_dir: Path, drawing_id: str) -> str:
    ids = drawing_entry.get("gateway_job_ids") or []
    if isinstance(ids, list) and ids:
        return str(ids[0])
    meta_dir = run_dir / "drawings" / drawing_id / "stages" / "meta"
    if meta_dir.is_dir():
        for p in sorted(meta_dir.glob("*_status.json")):
            doc = _read_json(p)
            if doc and doc.get("job_id"):
                return str(doc["job_id"])
            # 文件名 jobid_status.json
            stem = p.name.replace("_status.json", "")
            if stem:
                return stem
    return ""


class NodeCheckStore:
    def __init__(
        self,
        node_checks_dir: Path,
        runs_dir: Path,
        datasets: DatasetStore,
        gateway: GatewayClient,
        *,
        concurrency: Optional[int] = None,
        drawing_timeout_sec: Optional[float] = None,
    ) -> None:
        self.root = Path(node_checks_dir)
        self.root.mkdir(parents=True, exist_ok=True)
        self.runs_dir = Path(runs_dir)
        self.datasets = datasets
        self.gateway = gateway
        self.concurrency = max(1, int(concurrency or resolve_node_check_concurrency()))
        self.drawing_timeout_sec = float(
            drawing_timeout_sec
            if drawing_timeout_sec is not None and float(drawing_timeout_sec) > 0
            else resolve_node_check_drawing_timeout()
        )
        self._lock = threading.Lock()

    def _check_dir(self, check_id: str) -> Path:
        return self.root / check_id

    def list_checks(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        if not self.root.is_dir():
            return out
        for p in sorted(self.root.iterdir(), reverse=True):
            if not p.is_dir():
                continue
            man = _read_json(p / "manifest.json")
            if man:
                out.append(self._enrich_check_meta(man))
        return out

    def get_check(self, check_id: str) -> Dict[str, Any]:
        d = self._check_dir(check_id)
        man = _read_json(d / "manifest.json")
        if not man:
            raise KeyError(f"node_check 不存在: {check_id}")
        summary = _read_json(d / "summary.json") or {}
        summary = self._ensure_summary_micro(check_id, summary)
        return {**self._enrich_check_meta(man), "summary": summary}

    def _ensure_summary_micro(self, check_id: str, summary: Dict[str, Any]) -> Dict[str, Any]:
        """旧 summary 缺 none_correct/partial 时，从各图 score.json / drawings 行补齐。"""
        out = dict(summary)
        micro = dict(out.get("micro") or {})
        need = (
            micro.get("none_correct_n") is None
            or micro.get("partial_n") is None
            or micro.get("drawings_with_gt_n") is None
        )
        if not need:
            return out
        drawings = list(out.get("drawings") or [])
        enriched_rows: List[Dict[str, Any]] = []
        for row in drawings:
            if not isinstance(row, dict):
                continue
            r = dict(row)
            did = str(r.get("drawing_id") or "")
            if (
                did
                and (r.get("none_correct_n") is None or r.get("partial_n") is None)
            ):
                score = _read_json(self._check_dir(check_id) / "drawings" / did / "score.json") or {}
                if score:
                    r.setdefault("none_correct_n", int(score.get("none_correct_n") or 0))
                    r.setdefault("partial_n", int(score.get("partial_n") or 0))
                    r.setdefault(
                        "none_correct_rate",
                        score.get("none_correct_rate"),
                    )
                    r.setdefault("partial_rate", score.get("partial_rate"))
            enriched_rows.append(r)
        if enriched_rows:
            out["drawings"] = enriched_rows
            out["micro"] = {
                **micro,
                **_aggregate_tag_micro(enriched_rows),
                # 保留旧 miss/wrong（若有）被 aggregate 覆盖为求和结果
            }
        elif micro.get("scored_n"):
            # 无 drawings 行时至少补 rate 占位
            scored = int(micro.get("scored_n") or 0)
            exact = int(micro.get("exact_n") or 0)
            none_n = int(micro.get("none_correct_n") or 0)
            partial_n = int(micro.get("partial_n") or 0)
            out["micro"] = {
                **micro,
                "none_correct_n": none_n,
                "partial_n": partial_n,
                "exact_rate": micro.get("exact_rate")
                if micro.get("exact_rate") is not None
                else ((exact / scored) if scored else None),
                "none_correct_rate": (none_n / scored) if scored else None,
                "partial_rate": (partial_n / scored) if scored else None,
            }
        return out

    def _enrich_check_meta(self, man: Dict[str, Any]) -> Dict[str, Any]:
        """补全展示用字段（旧 manifest 无 source_run_name 时回查 Run）。"""
        out = dict(man)
        if not str(out.get("source_run_name") or "").strip():
            rid = str(out.get("source_run_id") or "")
            run_man = _read_json(self.runs_dir / rid / "manifest.json") if rid else None
            name = str((run_man or {}).get("name") or "").strip()
            out["source_run_name"] = name or rid or "—"
        # 墙钟耗时：已结束用 duration_sec；进行中用 started_at→现在
        st = str(out.get("status") or "").upper()
        dur = out.get("duration_sec")
        if dur is None and out.get("started_at") and out.get("finished_at"):
            dur = _duration_sec_between(out.get("started_at"), out.get("finished_at"))
            if dur is not None:
                out["duration_sec"] = dur
        if dur is None and st in ("RUNNING", "PENDING") and out.get("started_at"):
            live = _duration_sec_between(out.get("started_at"), _utc_now())
            if live is not None:
                out["duration_sec"] = live
                out["duration_live"] = True
        return out

    def update_drawing_gt_e(
        self,
        check_id: str,
        drawing_id: str,
        *,
        areas: Dict[str, Any],
        reviewer: str = "eval-expert",
        notes: str = "",
    ) -> Dict[str, Any]:
        """单节点校验页局部更新 GT-E（标题栏/附加栏/明细栏/技术要求）。

        写回数据集 ``text_fields.json``，并重打本图分、刷新 summary 中该图条目。
        """
        d = self._check_dir(check_id)
        man = _read_json(d / "manifest.json")
        if not man:
            raise KeyError(f"node_check 不存在: {check_id}")
        if str(man.get("kind") or "").strip().lower() != "text_fields":
            raise ValueError("仅结构化节点校验支持在此编辑 GT-E")
        dataset_id = str(man.get("dataset_id") or "").strip()
        if not dataset_id:
            raise ValueError("无法解析 dataset_id")
        did = str(drawing_id or "").strip()
        if not did:
            raise ValueError("drawing_id 为空")

        allowed = ("title_block", "additional_block", "bom", "technical_requirements")
        patch = {k: areas.get(k) for k in allowed if k in (areas or {})}
        if not patch:
            raise ValueError(
                "请至少提交 title_block / additional_block / bom / technical_requirements 之一"
            )

        existing = self.datasets.read_gt_json(dataset_id, did, "text_fields.json")
        if not isinstance(existing, dict):
            existing = {"drawing_id": did}

        merged = dict(existing)
        for key, val in patch.items():
            if not isinstance(val, list):
                raise ValueError(f"{key} 须为数组")
            merged[key] = val
        merged["drawing_id"] = did

        saved = self.datasets.save_gt_e(
            dataset_id,
            did,
            merged,
            reviewer=reviewer or "eval-expert",
            notes=notes or "node-check inline edit",
            source_run_id=str(man.get("source_run_id") or ""),
        )

        # 重打本图分并写回 summary
        row = self._rescore_one_text_fields_drawing(check_id, dataset_id, did)
        summ = _read_json(d / "summary.json") or {}
        drawings = list(summ.get("drawings") or [])
        found = False
        for i, old in enumerate(drawings):
            if isinstance(old, dict) and str(old.get("drawing_id") or "") == did:
                drawings[i] = {**old, **row}
                found = True
                break
        if not found:
            drawings.append(row)
        summ["drawings"] = drawings
        summ["micro"] = _aggregate_fields_micro(drawings)
        summ["gt_e_updated_at"] = _utc_now()
        _write_json(d / "summary.json", summ)

        detail = self.get_drawing(check_id, did)
        return {
            "ok": True,
            "saved": saved,
            "drawing": detail,
            "summary_row": row,
            "micro": summ.get("micro"),
        }

    def get_drawing(self, check_id: str, drawing_id: str) -> Dict[str, Any]:
        base = self._check_dir(check_id) / "drawings" / drawing_id
        if not base.is_dir():
            raise KeyError(f"图纸结果不存在: {check_id}/{drawing_id}")
        man = self._enrich_check_meta(_read_json(self._check_dir(check_id) / "manifest.json") or {})
        score = _read_json(base / "score.json") or {}
        rows_doc = _read_json(base / "rows.json") or {}
        rows = rows_doc.get("rows") or []
        meta = _read_json(base / "meta.json") or {}
        bbox_src = None
        ts = rows_doc.get("target_size")
        if isinstance(ts, (list, tuple)) and len(ts) >= 2 and ts[0] and ts[1]:
            bbox_src = (float(ts[0]), float(ts[1]))
        else:
            bbox_src = _coerce_wh(meta.get("page_size")) or _coerce_wh(
                (_read_json(base / "pred_tags.json") or {}).get("page_size")
            )
        viz_page = base / "viz_page.png"
        if not viz_page.is_file():
            for ext in (".jpg", ".jpeg", ".webp"):
                alt = base / f"viz_page{ext}"
                if alt.is_file():
                    viz_page = alt
                    break
        viz = self._build_drawing_viz(
            source_run_id=str(man.get("source_run_id") or ""),
            drawing_id=drawing_id,
            rows=rows if isinstance(rows, list) else [],
            score=score,
            bbox_src=bbox_src,
            viz_page=viz_page if viz_page.is_file() else None,
            check_id=check_id,
        )
        out: Dict[str, Any] = {
            "drawing_id": drawing_id,
            "pred_tags": _read_json(base / "pred_tags.json") or {},
            "pred_fields": _read_json(base / "pred_fields.json") or {},
            "score": score,
            "rows": rows if isinstance(rows, list) else [],
            "status": meta.get("status"),
            "error": meta.get("error"),
            "retag_mode": meta.get("retag_mode"),
            "extract_mode": meta.get("extract_mode"),
            "crop_source": meta.get("crop_source") or man.get("crop_source"),
            "kind": man.get("kind"),
            "source_run_id": man.get("source_run_id"),
            "source_run_name": man.get("source_run_name"),
            "viz": viz,
        }
        if str(man.get("kind") or "") == "text_fields":
            enriched = self._enrich_text_fields_drawing(man, base, score, out["pred_fields"])
            out.update(enriched)
            # 用字段框覆盖默认打标 overlay，供右侧行点击联动
            fo = enriched.get("fields_overlay") or {}
            items = fo.get("items") or []
            if items:
                page_size = fo.get("page_size") or (out.get("viz") or {}).get("page_size") or {}
                viz_out = dict(out.get("viz") or {})
                viz_out["overlay"] = {"items": items}
                if page_size:
                    viz_out["page_size"] = page_size
                # 页面图：优先 node_check 自带 viz_page
                if (base / "viz_page.png").is_file():
                    viz_out["image_asset"] = "viz_page"
                    viz_out["_image_url"] = (
                        f"/api/node-checks/{check_id}/drawings/"
                        f"{drawing_id}/page-image"
                    )
                out["viz"] = viz_out
        return out

    def _enrich_text_fields_drawing(
        self,
        man: Dict[str, Any],
        base: Path,
        score: Dict[str, Any],
        pred_doc: Dict[str, Any],
    ) -> Dict[str, Any]:
        """为结构化详情补全字段行、来源标签、叠加框；旧 score 缺 tokens 时按 GT-E 即时重算。"""
        from eval_console_service.gt_text import TABLE_TAG_OPTIONS
        from eval_console_service.runs import _text_field_rows

        tag_zh = {str(o.get("value")): str(o.get("label_zh") or o.get("value")) for o in TABLE_TAG_OPTIONS}
        # note 区域固定技术要求
        tag_zh.setdefault("technical_requirements", "技术要求")

        pred_areas = pred_doc.get("text_areas") or pred_doc.get("merged") or {}
        if not isinstance(pred_areas, dict):
            pred_areas = {}
        tags_by_crop = pred_doc.get("tags_by_crop") or {}
        if not isinstance(tags_by_crop, dict):
            tags_by_crop = {}

        meta = _read_json(base / "meta.json") or {}
        page_wh = _coerce_wh(meta.get("page_size")) or _coerce_wh(pred_doc.get("page_size"))
        if (not page_wh) and (base / "viz_page.png").is_file():
            page_wh = _image_wh(base / "viz_page.png")
        coord_meta: Dict[str, Any] = {}
        if page_wh and page_wh[0] > 0 and page_wh[1] > 0:
            coord_meta["page_size"] = {"width": page_wh[0], "height": page_wh[1]}

        # 补 crops / OCR，便于字段缺细框时回退到 crop 框，并支持来源语义
        crops_list: List[Dict[str, Any]] = []
        raw_crops = pred_doc.get("crops")
        if isinstance(raw_crops, list):
            crops_list = [c for c in raw_crops if isinstance(c, dict)]
        if not crops_list:
            for stage2 in sorted(base.glob("**/stage2_crops")):
                for mp in sorted(stage2.glob("*_meta.json")):
                    doc = _read_json(mp)
                    if isinstance(doc, dict) and doc.get("crop_id"):
                        crops_list.append(doc)
        if crops_list:
            coord_meta["crops"] = crops_list

        ocr_data: Dict[str, Any] = {}
        raw_ocr = pred_doc.get("ocr_data")
        if isinstance(raw_ocr, dict):
            ocr_data = raw_ocr
        else:
            for ocr_dir in sorted(base.glob("**/stage3_ocr")):
                for op in sorted(ocr_dir.glob("*_ocr.json")):
                    doc = _read_json(op)
                    if not isinstance(doc, dict):
                        continue
                    cid = str(doc.get("crop_id") or op.name.replace("_ocr.json", ""))
                    if cid:
                        ocr_data[cid] = doc
        if ocr_data:
            coord_meta["ocr_data"] = ocr_data

        score_out = dict(score or {})
        dataset_id = str(man.get("dataset_id") or "")
        drawing_id = base.name
        gt_norm: Optional[Dict[str, Any]] = None
        if dataset_id:
            try:
                gt_e = self.datasets.read_gt_json(dataset_id, drawing_id, "text_fields.json")
                if isinstance(gt_e, dict):
                    gt_norm = normalize_gt_e_payload(gt_e, drawing_id=drawing_id)
            except Exception:
                logger.exception("read GT-E failed drawing=%s", drawing_id)
        # 有 GT-E 则按当前口径重算（便于迭代软匹配等规则；落盘供下次一致）
        if gt_norm is not None:
            try:
                score_out = score_gt_e_areas(gt_norm, pred_areas, gt_source="saved")
                _write_fields_score(base / "score.json", score_out)
            except Exception:
                logger.exception("enrich text_fields score failed drawing=%s", drawing_id)

        def _annotate(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
            out_rows: List[Dict[str, Any]] = []
            for r in rows:
                if not isinstance(r, dict):
                    continue
                rr = dict(r)
                cid = str(rr.get("source_crop") or "").strip()
                tags = tags_by_crop.get(cid) if cid else None
                if not isinstance(tags, list):
                    tags = []
                labels = [tag_zh.get(str(t), str(t)) for t in tags if str(t).strip()]
                if labels:
                    rr["source_crop_id"] = cid
                    rr["source_tags"] = [str(t) for t in tags]
                    rr["source_crop"] = f"{cid}（{'+'.join(labels)}）" if cid else "+".join(labels)
                elif cid:
                    rr["source_crop_id"] = cid
                    rr["source_crop"] = cid
                out_rows.append(rr)
            return out_rows

        field_rows = _annotate(_text_field_rows(pred_areas, coord_meta or None))
        gt_field_rows: List[Dict[str, Any]] = []
        if gt_norm is not None:
            gt_field_rows = _annotate(_text_field_rows(gt_norm, coord_meta or None))

        def _overlay_from_rows(rows: List[Dict[str, Any]], *, side: str) -> Dict[str, Any]:
            items: List[Dict[str, Any]] = []
            for r in rows:
                bb = r.get("bbox") or []
                if not isinstance(bb, (list, tuple)) or len(bb) < 4:
                    continue
                try:
                    xyxy = [float(bb[0]), float(bb[1]), float(bb[2]), float(bb[3])]
                except (TypeError, ValueError):
                    continue
                if xyxy[2] <= xyxy[0] or xyxy[3] <= xyxy[1]:
                    continue
                rid = str(r.get("id") or "")
                label = (
                    str(r.get("field_label") or r.get("text") or r.get("area_label") or rid)
                )[:24]
                items.append(
                    {
                        "id": rid,
                        "label": label,
                        "bbox": xyxy,
                        "kind": str(r.get("kind") or "text_field"),
                        "side": side,
                        "area": r.get("area"),
                    }
                )
            page_size = {}
            if page_wh and page_wh[0] > 0:
                page_size = {"width": page_wh[0], "height": page_wh[1]}
            return {"items": items, "page_size": page_size}

        return {
            "score": score_out,
            "field_rows": field_rows,
            "gt_field_rows": gt_field_rows,
            "text_areas": pred_areas,
            "gt_text_areas": gt_norm or {},
            "tags_by_crop": tags_by_crop,
            "tag_options": TABLE_TAG_OPTIONS,
            "fields_overlay": _overlay_from_rows(field_rows, side="pred"),
            "gt_fields_overlay": _overlay_from_rows(gt_field_rows, side="gt"),
            "page_size": {"width": page_wh[0], "height": page_wh[1]} if page_wh else None,
        }

    def drawing_page_image(self, check_id: str, drawing_id: str) -> Path:
        """可视化底图：优先 GT-A 同源 viz_page，否则回退 Run stages。"""
        base = self._check_dir(check_id) / "drawings" / drawing_id
        for name in ("viz_page.png", "viz_page.jpg", "viz_page.jpeg", "viz_page.webp"):
            p = base / name
            if p.is_file():
                return p
        man = _read_json(self._check_dir(check_id) / "manifest.json") or {}
        run_id = str(man.get("source_run_id") or "")
        stage_dir = self.runs_dir / run_id / "drawings" / drawing_id / "stages"
        img = _find_stage_image(stage_dir) if stage_dir.is_dir() else None
        if img is None:
            raise KeyError(f"无可视化底图: {check_id}/{drawing_id}")
        return img

    def delete_check(self, check_id: str) -> None:
        d = self._check_dir(check_id)
        if not d.is_dir() or not (d / "manifest.json").is_file():
            raise KeyError(f"node_check 不存在: {check_id}")
        shutil.rmtree(d)

    def allocate_display_name(self, base_name: str) -> str:
        """同名展示名自动追加 -2、-3…，允许多条校验并存而不互相覆盖。"""
        base = re.sub(r"\s+", " ", str(base_name or "").strip())[:100] or "未命名校验"
        used: set[str] = set()
        for meta in self.list_checks():
            custom = str(meta.get("display_name") or "").strip()
            if custom:
                used.add(custom)
            # 列表默认标题：结构化校验 · {source_run_name}
            kind = str(meta.get("kind") or "").strip().lower()
            prefix = "结构化校验" if kind == "text_fields" else "打标校验"
            src = str(meta.get("source_run_name") or meta.get("source_run_id") or "").strip()
            if src:
                used.add(f"{prefix} · {src}")
            if custom:
                continue
            if src:
                used.add(src)
        if base not in used:
            return base
        for i in range(2, 200):
            cand = f"{base}-{i}"
            if cand not in used:
                return cand
        return f"{base}-{uuid.uuid4().hex[:4]}"

    def purge_drawing(self, dataset_id: str, drawing_id: str) -> List[str]:
        """从属于该数据集的单节点校验中抹除指定图纸，并重算 summary。"""
        ds = str(dataset_id or "").strip()
        did = str(drawing_id or "").strip()
        if not ds or not did:
            return []
        touched: List[str] = []
        for meta in self.list_checks():
            cid = str(meta.get("check_id") or "")
            if not cid:
                continue
            if str(meta.get("dataset_id") or "") != ds:
                continue
            d = self._check_dir(cid)
            man = _read_json(d / "manifest.json") or {}
            ids = [str(x) for x in (man.get("drawing_ids") or []) if str(x).strip()]
            dwg_dir = d / "drawings" / did
            changed = did in ids or dwg_dir.is_dir()
            if not changed:
                # summary 里也可能残留
                summ0 = _read_json(d / "summary.json") or {}
                drawings0 = summ0.get("drawings") if isinstance(summ0, dict) else None
                if isinstance(drawings0, list) and any(
                    str((x or {}).get("drawing_id") or "") == did for x in drawings0 if isinstance(x, dict)
                ):
                    changed = True
            if not changed:
                continue
            if dwg_dir.is_dir():
                shutil.rmtree(dwg_dir)
            new_ids = [x for x in ids if x != did]
            self._update_manifest(cid, drawing_ids=new_ids)
            summ = _read_json(d / "summary.json") or {}
            if isinstance(summ, dict) and isinstance(summ.get("drawings"), list):
                per = [
                    x
                    for x in summ["drawings"]
                    if isinstance(x, dict) and str(x.get("drawing_id") or "") != did
                ]
                summ["drawings"] = per
                kind = str(man.get("kind") or meta.get("kind") or "").strip().lower()
                if kind == "text_fields":
                    summ["micro"] = _aggregate_fields_micro(per)
                summ["purged_drawing_at"] = _utc_now()
                _write_json(d / "summary.json", summ)
            touched.append(cid)
        return touched

    def prune_history_keep_latest(
        self,
        *,
        kinds: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        """每个数据集、每种节点（打标/结构化）只保留最新一条，删除更旧历史。

        返回 ``{deleted: [...], kept: [...]}``。
        """
        want = {str(k).strip().lower() for k in (kinds or ("table_tags", "text_fields")) if str(k).strip()}
        by_key: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        for meta in self.list_checks():
            kind = str(meta.get("kind") or "").strip().lower()
            if kind not in want:
                continue
            ds = str(meta.get("dataset_id") or "").strip() or "_unknown_"
            by_key.setdefault((kind, ds), []).append(meta)

        deleted: List[str] = []
        kept: List[str] = []
        for (_kind, _ds), items in by_key.items():
            def _ts(m: Dict[str, Any]) -> str:
                return str(m.get("created_at") or m.get("updated_at") or m.get("check_id") or "")

            ordered = sorted(items, key=_ts, reverse=True)
            if not ordered:
                continue
            keep_id = str(ordered[0].get("check_id") or "")
            if keep_id:
                kept.append(keep_id)
            for old in ordered[1:]:
                cid = str(old.get("check_id") or "")
                if not cid:
                    continue
                try:
                    self.delete_check(cid)
                    deleted.append(cid)
                except KeyError:
                    continue
        return {"deleted": deleted, "kept": kept, "deleted_n": len(deleted), "kept_n": len(kept)}

    def rename_check(self, check_id: str, display_name: str) -> Dict[str, Any]:
        """重命名校验历史展示名（不改 check_id / 源 Run）。"""
        name = re.sub(r"\s+", " ", str(display_name or "").strip())[:120]
        if not name:
            raise ValueError("名称不能为空")
        d = self._check_dir(check_id)
        if not (d / "manifest.json").is_file():
            raise KeyError(f"node_check 不存在: {check_id}")
        self._update_manifest(check_id, display_name=name)
        return self._enrich_check_meta(_read_json(d / "manifest.json") or {})

    def rescore_check(self, check_id: str) -> Dict[str, Any]:
        """用最新数据集真值对已有 pred 重打分，不重跑 VLM。

        - table_tags：刷新 GT-T 对比
        - text_fields：刷新 GT-E 对比
        """
        d = self._check_dir(check_id)
        man = _read_json(d / "manifest.json")
        if not man:
            raise KeyError(f"node_check 不存在: {check_id}")
        st = str(man.get("status") or "").upper()
        if st in ("RUNNING", "PENDING"):
            raise ValueError("校验进行中，请完成后再刷新结果")

        kind = str(man.get("kind") or "table_tags").strip().lower()
        if kind == "text_fields":
            return self._rescore_text_fields_check(check_id, man)

        dataset_id = str(man.get("dataset_id") or "")
        source_run_id = str(man.get("source_run_id") or "")
        if not dataset_id and source_run_id:
            run_man = _read_json(self.runs_dir / source_run_id / "manifest.json") or {}
            dataset_id = str(run_man.get("dataset_id") or "")
        if not dataset_id:
            raise ValueError("无法解析 dataset_id，无法加载最新真值")

        order = [str(x) for x in (man.get("drawing_ids") or []) if str(x).strip()]
        drawings_root = d / "drawings"
        if not order and drawings_root.is_dir():
            order = sorted(p.name for p in drawings_root.iterdir() if p.is_dir())

        results_by_id: Dict[str, Dict[str, Any]] = {}
        fewshot_enabled = man.get("fewshot_enabled")
        fewshot_n = man.get("fewshot_n")
        for did in order:
            row = self._rescore_one_drawing(check_id, dataset_id, did)
            results_by_id[did] = row
            if row.get("fewshot_enabled") is not None:
                fewshot_enabled = row.get("fewshot_enabled")
            if row.get("fewshot_n") is not None:
                fewshot_n = row.get("fewshot_n")

        per_drawing = [results_by_id[i] for i in order if i in results_by_id]
        slim: List[Dict[str, Any]] = []
        for r in per_drawing:
            slim.append(
                {k: v for k, v in r.items() if k not in ("fewshot_enabled", "fewshot_n")}
            )

        prev_sum = _read_json(d / "summary.json") or {}
        summary = {
            "kind": "table_tags",
            "drawings": slim,
            "micro": _aggregate_tag_micro(slim),
            "tag_options": TABLE_TAG_OPTIONS,
            "fewshot_enabled": fewshot_enabled,
            "fewshot_n": fewshot_n,
            "concurrency": prev_sum.get("concurrency") or man.get("concurrency"),
            "drawing_timeout_sec": prev_sum.get("drawing_timeout_sec"),
            "rescored_at": _utc_now(),
        }
        _write_json(d / "summary.json", summary)

        failed = sum(1 for x in slim if str(x.get("status") or "").upper() == "FAILED")
        status = "DONE" if failed == 0 else ("PARTIAL" if failed < len(slim) else "FAILED")
        self._update_manifest(
            check_id,
            status=status,
            dataset_id=dataset_id,
            fewshot_enabled=fewshot_enabled,
            fewshot_n=fewshot_n,
            error_message="" if failed == 0 else f"{failed} 张失败",
            rescored_at=_utc_now(),
        )
        return self.get_check(check_id)

    def force_finalize_check(self, check_id: str) -> Dict[str, Any]:
        """强制收尾卡住的 RUNNING 校验（按盘上 meta/score 重建 summary，不重跑 VLM）。"""
        detail = self.get_check(check_id)
        st = str(detail.get("status") or "").upper()
        check_dir = self._check_dir(check_id)
        backup = _read_json(check_dir / "summary.before_merge.json") or {}
        rerun_ids = [str(x) for x in (backup.get("_rerun_ids") or []) if str(x).strip()]
        man = _read_json(check_dir / "manifest.json") or {}

        def _row_from_disk(did: str) -> Dict[str, Any]:
            d_out = check_dir / "drawings" / did
            meta = _read_json(d_out / "meta.json") or {"drawing_id": did}
            score = _read_json(d_out / "score.json") or {}
            status = str(meta.get("status") or "FAILED").upper()
            if status == "RUNNING":
                meta = {
                    **meta,
                    "status": "FAILED",
                    "error": meta.get("error") or "强制收尾：仍为 RUNNING",
                    "force_finalized": True,
                }
                _write_json(d_out / "meta.json", meta)
                status = "FAILED"
            if score:
                scored = _score_with_aliases(dict(score))
                return _drawing_result_from_score(
                    drawing_id=did,
                    status=status
                    if status in ("DONE", "FAILED", "SKIPPED_NO_GT", "PARTIAL")
                    else "FAILED",
                    score=scored,
                    retag_mode=meta.get("retag_mode"),
                    crop_source=meta.get("crop_source") or man.get("crop_source"),
                    fewshot_enabled=meta.get("fewshot_enabled"),
                    fewshot_n=meta.get("fewshot_n"),
                    error=str(meta.get("error") or ""),
                )
            return {
                "drawing_id": did,
                "status": status if status != "RUNNING" else "FAILED",
                "error": str(meta.get("error") or ""),
                "exact_n": int(meta.get("exact_n") or 0),
                "miss_n": 0,
                "wrong_n": 0,
                "scored_n": int(meta.get("scored_n") or 0),
                "crop_source": meta.get("crop_source") or man.get("crop_source"),
                "retag_mode": meta.get("retag_mode"),
            }

        if rerun_ids:
            keep_rows = [
                r
                for r in (backup.get("drawings") or [])
                if isinstance(r, dict) and str(r.get("drawing_id") or "") not in set(rerun_ids)
            ]
            order_ids: List[str] = []
            for r in backup.get("drawings") or []:
                if isinstance(r, dict):
                    did = str(r.get("drawing_id") or "")
                    if did and did not in order_ids:
                        order_ids.append(did)
            for did in man.get("drawing_ids") or []:
                s = str(did)
                if s and s not in order_ids:
                    order_ids.append(s)
            new_by = {did: _row_from_disk(did) for did in rerun_ids}
            keep_by = {
                str(r.get("drawing_id") or ""): r
                for r in keep_rows
                if r.get("drawing_id")
            }
            merged: List[Dict[str, Any]] = []
            seen: Set[str] = set()
            for did in order_ids:
                if did in new_by:
                    merged.append(new_by[did])
                    seen.add(did)
                elif did in keep_by:
                    merged.append(keep_by[did])
                    seen.add(did)
            for did, row in new_by.items():
                if did not in seen:
                    merged.append(row)
        else:
            ids = [str(x) for x in (man.get("drawing_ids") or []) if str(x).strip()]
            if not ids:
                ids = [
                    p.name
                    for p in sorted((check_dir / "drawings").iterdir())
                    if p.is_dir()
                ]
            merged = [_row_from_disk(did) for did in ids]

        slim = [
            {k: v for k, v in r.items() if k not in ("fewshot_enabled", "fewshot_n")}
            for r in merged
        ]
        fewshot_enabled = man.get("fewshot_enabled")
        fewshot_n = man.get("fewshot_n")
        for r in merged:
            if r.get("fewshot_enabled") is not None:
                fewshot_enabled = r.get("fewshot_enabled")
            if r.get("fewshot_n") is not None:
                fewshot_n = r.get("fewshot_n")
        kind = str(man.get("kind") or "table_tags").strip().lower()
        if kind == "text_fields":
            # 结构化：从 disk score 重建字段级行（_row_from_disk 仍偏打标字段）
            field_rows: List[Dict[str, Any]] = []
            for r in slim:
                did = str(r.get("drawing_id") or "")
                d_out = check_dir / "drawings" / did
                meta = _read_json(d_out / "meta.json") or {}
                score = _read_json(d_out / "score.json") or {}
                ba = score.get("by_area") or {}
                by_area_slim = {
                    str(k): {
                        "tp": int(b.get("tp") or 0),
                        "fp": int(b.get("fp") or 0),
                        "fn": int(b.get("fn") or 0),
                        "precision": b.get("precision"),
                        "recall": b.get("recall"),
                        "f1": b.get("f1"),
                        "wrong_n": int(b.get("wrong_n") or 0),
                    }
                    for k, b in (ba.items() if isinstance(ba, dict) else [])
                    if isinstance(b, dict)
                }
                status = str(meta.get("status") or r.get("status") or "FAILED")
                has_gt = bool(meta.get("has_gt")) or bool(score.get("tp") is not None and status == "DONE")
                field_rows.append(
                    {
                        "drawing_id": did,
                        "status": status,
                        "error": str(meta.get("error") or r.get("error") or ""),
                        "has_gt": has_gt and status == "DONE",
                        "tp": int(score.get("tp") or meta.get("tp") or 0),
                        "fp": int(score.get("fp") or meta.get("fp") or 0),
                        "fn": int(score.get("fn") or meta.get("fn") or 0),
                        "precision": score.get("precision") if score.get("precision") is not None else meta.get("precision"),
                        "recall": score.get("recall") if score.get("recall") is not None else meta.get("recall"),
                        "f1": score.get("f1") if score.get("f1") is not None else meta.get("f1"),
                        "wrong_n": int(score.get("wrong_n") or 0),
                        "by_area": by_area_slim,
                        "crop_source": "gt_a",
                    }
                )
            summary = {
                "kind": "text_fields",
                "drawings": field_rows,
                "micro": _aggregate_fields_micro(field_rows),
                "force_finalized": True,
                "force_finalized_at": _utc_now(),
                "was_status": st,
            }
            slim = field_rows
        else:
            summary = {
                "kind": "table_tags",
                "drawings": slim,
                "micro": _aggregate_tag_micro(slim),
                "tag_options": TABLE_TAG_OPTIONS,
                "fewshot_enabled": fewshot_enabled,
                "fewshot_n": fewshot_n,
                "force_finalized": True,
                "force_finalized_at": _utc_now(),
                "was_status": st,
            }
        _write_json(check_dir / "summary.json", summary)
        failed = sum(1 for x in slim if x.get("status") == "FAILED")
        status = (
            "DONE"
            if failed == 0
            else ("PARTIAL" if failed < len(slim) else "FAILED")
        )
        finished_at = _utc_now()
        started_at = str(man.get("started_at") or man.get("created_at") or "")
        self._update_manifest(
            check_id,
            status=status,
            progress={
                "done": len(slim),
                "total": len(slim),
                "current": "",
                "pending": [],
            },
            fewshot_enabled=fewshot_enabled,
            fewshot_n=fewshot_n,
            error_message="" if failed == 0 else f"{failed} 张失败（含强制收尾）",
            finished_at=finished_at,
            duration_sec=_duration_sec_between(started_at, finished_at),
            force_finalized_at=_utc_now(),
        )
        return self.get_check(check_id)

    def rerun_from_check(
        self,
        check_id: str,
        *,
        filters: Sequence[str],
        destination: str = "new",
        drawing_ids: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        """按判定类型筛选图纸重跑。

        destination:
          - new：另开一条校验历史（默认）
          - merge：合并回本条校验（仅覆盖所选图纸的 pred/score，保留其余图）

        filters:
          - table_tags：exact | partial | none_correct
          - text_fields：f100 | f90 | f60 | flt60（按整图 F1 分档）

        drawing_ids:
          - 若非空则只重跑这些图（优先于 filters；用于续跑/显式子集）
        """
        dest = str(destination or "new").strip().lower()
        if dest not in ("new", "merge"):
            raise ValueError("destination 仅支持 new | merge")

        detail = self.get_check(check_id)
        st = str(detail.get("status") or "").upper()
        if st in ("RUNNING", "PENDING"):
            raise ValueError("原校验仍在进行中，请完成后再重跑")
        kind = str(detail.get("kind") or "table_tags").strip().lower()

        if kind == "text_fields":
            return self._rerun_text_fields_from_check(
                check_id,
                detail=detail,
                filters=filters,
                destination=dest,
                drawing_ids=drawing_ids,
            )
        if kind != "table_tags":
            raise ValueError(f"不支持的节点类型重跑: {kind}")

        allowed = {"exact", "partial", "none_correct"}
        want = [str(f).strip() for f in (filters or []) if str(f).strip() in allowed]
        explicit_ids = [str(x).strip() for x in (drawing_ids or []) if str(x).strip()]
        if not want and not explicit_ids:
            raise ValueError("请至少选择：完全正确 / 少选或多选 / 完全没选对")

        source_run_id = str(detail.get("source_run_id") or "")
        if not source_run_id:
            raise ValueError("原校验缺少 source_run_id")
        crop_source = str(detail.get("crop_source") or "gt_a")
        drawings = list((detail.get("summary") or {}).get("drawings") or [])
        ids: List[str] = []
        used_explicit = bool(explicit_ids)
        if explicit_ids:
            known = {
                str(row.get("drawing_id") or "").strip()
                for row in drawings
                if isinstance(row, dict) and row.get("drawing_id")
            }
            for did in explicit_ids:
                if did in known and did not in ids:
                    ids.append(did)
            if not ids:
                raise ValueError("drawing_ids 在原校验中均不存在")
        else:
            for row in drawings:
                if not isinstance(row, dict):
                    continue
                buckets = _drawing_row_tag_buckets(row)
                if any(buckets.get(f) for f in want):
                    did = str(row.get("drawing_id") or "").strip()
                    if did and did not in ids:
                        ids.append(did)
            if not ids:
                raise ValueError("所选判定类型下没有可重跑的图纸")

        label_map = {
            "exact": "完全正确",
            "partial": "少选或多选",
            "none_correct": "完全没选对",
        }
        if used_explicit and not want:
            filter_zh = f"指定{len(ids)}张"
        else:
            filter_zh = "+".join(label_map[f] for f in want)

        if dest == "merge":
            return self._merge_rerun_into_check(
                check_id,
                drawing_ids=ids,
                filters=want,
                filter_zh=filter_zh,
            )

        man = self.create_table_tags_check(
            source_run_id=source_run_id,
            drawing_ids=ids,
            crop_source=crop_source,
        )
        new_id = str(man.get("check_id") or "")
        parent_title = str(
            detail.get("display_name")
            or detail.get("source_run_name")
            or check_id
        ).strip()
        disp = f"重跑·{filter_zh}·{len(ids)}张"
        if parent_title:
            disp = f"{disp} ← {parent_title[:48]}"
        try:
            self.rename_check(new_id, disp)
        except Exception:
            pass
        self._update_manifest(
            new_id,
            parent_check_id=check_id,
            rerun_filters=want,
            rerun_drawing_n=len(ids),
            rerun_destination="new",
        )
        return self._enrich_check_meta(_read_json(self._check_dir(new_id) / "manifest.json") or man)

    def _rerun_text_fields_from_check(
        self,
        check_id: str,
        *,
        detail: Dict[str, Any],
        filters: Sequence[str],
        destination: str,
        drawing_ids: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        """结构化节点：按整图 F1 分档筛选后重跑抽取。"""
        allowed = {"f100", "f90", "f60", "flt60"}
        want = [str(f).strip() for f in (filters or []) if str(f).strip() in allowed]
        explicit_ids = [str(x).strip() for x in (drawing_ids or []) if str(x).strip()]
        if not want and not explicit_ids:
            raise ValueError("请至少选择：F1=100% / 90~100 / 60~90 / 60以下")

        source_run_id = str(detail.get("source_run_id") or "")
        if not source_run_id:
            raise ValueError("原校验缺少 source_run_id")
        drawings = list((detail.get("summary") or {}).get("drawings") or [])
        ids: List[str] = []
        used_explicit = bool(explicit_ids)
        if explicit_ids:
            known = {
                str(row.get("drawing_id") or "").strip()
                for row in drawings
                if isinstance(row, dict) and row.get("drawing_id")
            }
            for did in explicit_ids:
                if did in known and did not in ids:
                    ids.append(did)
            if not ids:
                raise ValueError("drawing_ids 在原校验中均不存在")
        else:
            for row in drawings:
                if not isinstance(row, dict):
                    continue
                tier = _text_fields_f1_tier(row)
                if tier in want:
                    did = str(row.get("drawing_id") or "").strip()
                    if did and did not in ids:
                        ids.append(did)
            if not ids:
                raise ValueError("所选 F1 分档下没有可重跑的图纸")

        label_map = {
            "f100": "F1=100%",
            "f90": "F1 90~100%",
            "f60": "F1 60~90%",
            "flt60": "F1<60%",
        }
        if used_explicit and not want:
            filter_zh = f"指定{len(ids)}张"
        else:
            filter_zh = "+".join(label_map[f] for f in want)

        if destination == "merge":
            return self._merge_rerun_text_fields_into_check(
                check_id,
                drawing_ids=ids,
                filters=want,
                filter_zh=filter_zh,
            )

        man = self.create_text_fields_check(
            source_run_id=source_run_id,
            drawing_ids=ids,
            crop_source="gt_a",
        )
        new_id = str(man.get("check_id") or "")
        parent_title = str(
            detail.get("display_name")
            or detail.get("source_run_name")
            or check_id
        ).strip()
        disp = f"重跑·{filter_zh}·{len(ids)}张"
        if parent_title:
            disp = f"{disp} ← {parent_title[:48]}"
        try:
            self.rename_check(new_id, disp)
        except Exception:
            pass
        self._update_manifest(
            new_id,
            parent_check_id=check_id,
            rerun_filters=want,
            rerun_drawing_n=len(ids),
            rerun_destination="new",
        )
        return self._enrich_check_meta(_read_json(self._check_dir(new_id) / "manifest.json") or man)

    def _merge_rerun_text_fields_into_check(
        self,
        check_id: str,
        *,
        drawing_ids: Sequence[str],
        filters: Sequence[str],
        filter_zh: str,
    ) -> Dict[str, Any]:
        """在同一 text_fields check 内重跑子集并合并 summary。"""
        detail = self.get_check(check_id)
        source_run_id = str(detail.get("source_run_id") or "")
        dataset_id = str(detail.get("dataset_id") or "")
        want_ids = [str(x).strip() for x in drawing_ids if str(x).strip()]
        if not want_ids:
            raise ValueError("没有可重跑的图纸")
        want_set = set(want_ids)

        run_dir = self.runs_dir / source_run_id
        man_run = _read_json(run_dir / "manifest.json")
        if not man_run:
            raise KeyError(f"Run 不存在: {source_run_id}")
        if not dataset_id:
            dataset_id = str(man_run.get("dataset_id") or "")
        by_id = {
            str(d.get("drawing_id")): d
            for d in (man_run.get("drawings") or [])
            if isinstance(d, dict) and d.get("drawing_id")
        }
        selected: List[Dict[str, Any]] = []
        for did in want_ids:
            if did in by_id:
                selected.append(by_id[did])
            else:
                selected.append({"drawing_id": did})

        check_dir = self._check_dir(check_id)
        prev_sum = _read_json(check_dir / "summary.json") or {}
        prev_rows = [r for r in (prev_sum.get("drawings") or []) if isinstance(r, dict)]
        order_ids: List[str] = []
        for r in prev_rows:
            did = str(r.get("drawing_id") or "")
            if did and did not in order_ids:
                order_ids.append(did)
        man = _read_json(check_dir / "manifest.json") or {}
        for did in man.get("drawing_ids") or []:
            s = str(did)
            if s and s not in order_ids:
                order_ids.append(s)
        for did in want_ids:
            if did not in order_ids:
                order_ids.append(did)

        keep_rows = [r for r in prev_rows if str(r.get("drawing_id") or "") not in want_set]
        _write_json(
            check_dir / "summary.before_merge.json",
            {
                **prev_sum,
                "drawings": prev_rows,
                "_backup_at": _utc_now(),
                "_rerun_ids": want_ids,
            },
        )
        self._update_manifest(
            check_id,
            status="PENDING",
            progress={"done": 0, "total": len(selected), "current": ""},
            finished_at="",
            duration_sec=None,
            error_message="",
            rerun_filters=list(filters),
            rerun_drawing_n=len(selected),
            rerun_destination="merge",
            last_merge_note=f"合并重跑·{filter_zh}·{len(selected)}张",
        )
        t = threading.Thread(
            target=self._run_text_fields_check_merge,
            args=(
                check_id,
                source_run_id,
                dataset_id,
                selected,
                keep_rows,
                order_ids,
            ),
            daemon=True,
            name=f"node-check-tf-merge-{check_id}",
        )
        t.start()
        return self.get_check(check_id)

    def _run_text_fields_check_merge(
        self,
        check_id: str,
        source_run_id: str,
        dataset_id: str,
        selected: List[Dict[str, Any]],
        keep_rows: List[Dict[str, Any]],
        order_ids: List[str],
    ) -> None:
        """重跑结构化子集后与 keep_rows 合并写回 summary。"""
        self._run_text_fields_check(check_id, source_run_id, dataset_id, selected)
        new_sum = _read_json(self._check_dir(check_id) / "summary.json") or {}
        new_by_id = {
            str(r.get("drawing_id") or ""): r
            for r in (new_sum.get("drawings") or [])
            if isinstance(r, dict) and r.get("drawing_id")
        }
        keep_by = {
            str(r.get("drawing_id") or ""): r
            for r in keep_rows
            if isinstance(r, dict) and r.get("drawing_id")
        }
        merged_rows: List[Dict[str, Any]] = []
        seen: Set[str] = set()
        for did in order_ids:
            if not did or did in seen:
                continue
            row = new_by_id.get(did) or keep_by.get(did)
            if row:
                merged_rows.append(row)
                seen.add(did)
        for did, row in new_by_id.items():
            if did and did not in seen:
                merged_rows.append(row)
                seen.add(did)

        micro = _aggregate_fields_micro(merged_rows)
        failed = sum(1 for x in merged_rows if str(x.get("status") or "").upper() == "FAILED")
        status = "DONE" if failed == 0 else ("PARTIAL" if failed < len(merged_rows) else "FAILED")
        finished_at = _utc_now()
        summary = {
            "kind": "text_fields",
            "drawings": merged_rows,
            "micro": micro,
            "merged_rerun": True,
            "drawing_n": len(merged_rows),
            "track": "pdf_text",
        }
        # 保留并发等元数据
        for k in ("concurrency", "drawing_timeout_sec"):
            if k in new_sum:
                summary[k] = new_sum[k]
        _write_json(self._check_dir(check_id) / "summary.json", summary)
        man = _read_json(self._check_dir(check_id) / "manifest.json") or {}
        started = str(man.get("started_at") or "")
        self._update_manifest(
            check_id,
            status=status,
            progress={"done": len(merged_rows), "total": len(merged_rows), "current": ""},
            finished_at=finished_at,
            duration_sec=_duration_sec_between(started, finished_at) if started else None,
            drawing_ids=[str(r.get("drawing_id")) for r in merged_rows if r.get("drawing_id")],
            error_message="" if failed == 0 else f"{failed} 张失败",
        )

    def _merge_rerun_into_check(
        self,
        check_id: str,
        *,
        drawing_ids: Sequence[str],
        filters: Sequence[str],
        filter_zh: str,
    ) -> Dict[str, Any]:
        """在同一 check 内重跑子集，合并覆盖 summary。"""
        detail = self.get_check(check_id)
        source_run_id = str(detail.get("source_run_id") or "")
        dataset_id = str(detail.get("dataset_id") or "")
        crop_source = str(detail.get("crop_source") or "gt_a")
        want_ids = [str(x).strip() for x in drawing_ids if str(x).strip()]
        if not want_ids:
            raise ValueError("没有可重跑的图纸")
        want_set = set(want_ids)

        run_dir = self.runs_dir / source_run_id
        man_run = _read_json(run_dir / "manifest.json")
        if not man_run:
            raise KeyError(f"Run 不存在: {source_run_id}")
        if not dataset_id:
            dataset_id = str(man_run.get("dataset_id") or "")
        by_id = {
            str(d.get("drawing_id")): d
            for d in (man_run.get("drawings") or [])
            if isinstance(d, dict) and d.get("drawing_id")
        }
        selected: List[Dict[str, Any]] = []
        for did in want_ids:
            if did in by_id:
                selected.append(by_id[did])
            else:
                selected.append({"drawing_id": did})
        if not selected:
            raise ValueError("源 Run 中找不到所选图纸")

        check_dir = self._check_dir(check_id)
        prev_sum = _read_json(check_dir / "summary.json") or {}
        prev_rows = [r for r in (prev_sum.get("drawings") or []) if isinstance(r, dict)]
        order_ids: List[str] = []
        for r in prev_rows:
            did = str(r.get("drawing_id") or "")
            if did and did not in order_ids:
                order_ids.append(did)
        man = _read_json(check_dir / "manifest.json") or {}
        for did in man.get("drawing_ids") or []:
            s = str(did)
            if s and s not in order_ids:
                order_ids.append(s)
        for did in want_ids:
            if did not in order_ids:
                order_ids.append(did)

        keep_rows = [
            r for r in prev_rows if str(r.get("drawing_id") or "") not in want_set
        ]
        _write_json(
            check_dir / "summary.before_merge.json",
            {
                **prev_sum,
                "drawings": prev_rows,
                "_backup_at": _utc_now(),
                "_rerun_ids": want_ids,
            },
        )

        self._update_manifest(
            check_id,
            status="PENDING",
            progress={"done": 0, "total": len(selected), "current": ""},
            finished_at="",
            duration_sec=None,
            error_message="",
            rerun_filters=list(filters),
            rerun_drawing_n=len(selected),
            rerun_destination="merge",
            last_merge_note=f"合并重跑·{filter_zh}·{len(selected)}张",
        )
        t = threading.Thread(
            target=self._run_table_tags_check_merge,
            args=(
                check_id,
                source_run_id,
                dataset_id,
                selected,
                crop_source,
                keep_rows,
                order_ids,
            ),
            daemon=True,
            name=f"node-check-merge-{check_id}",
        )
        t.start()
        return self.get_check(check_id)

    def _run_table_tags_check_merge(
        self,
        check_id: str,
        source_run_id: str,
        dataset_id: str,
        selected: List[Dict[str, Any]],
        crop_source: str,
        keep_rows: List[Dict[str, Any]],
        order_ids: List[str],
    ) -> None:
        """重跑子集后与 keep_rows 按 order_ids 合并写回 summary（同 check_id）。"""
        self._run_table_tags_check(
            check_id, source_run_id, dataset_id, selected, crop_source
        )
        new_sum = _read_json(self._check_dir(check_id) / "summary.json") or {}
        new_by_id = {
            str(r.get("drawing_id") or ""): r
            for r in (new_sum.get("drawings") or [])
            if isinstance(r, dict) and r.get("drawing_id")
        }
        keep_by = {
            str(r.get("drawing_id") or ""): r
            for r in keep_rows
            if isinstance(r, dict) and r.get("drawing_id")
        }
        merged_rows: List[Dict[str, Any]] = []
        seen: Set[str] = set()
        for did in order_ids:
            if not did or did in seen:
                continue
            row = new_by_id.get(did) or keep_by.get(did)
            if row:
                merged_rows.append(row)
                seen.add(did)
        for did, row in new_by_id.items():
            if did and did not in seen:
                merged_rows.append(row)
                seen.add(did)

        man = _read_json(self._check_dir(check_id) / "manifest.json") or {}
        fewshot_enabled = new_sum.get("fewshot_enabled")
        fewshot_n = new_sum.get("fewshot_n")
        if fewshot_enabled is None:
            fewshot_enabled = man.get("fewshot_enabled")
        if fewshot_n is None:
            fewshot_n = man.get("fewshot_n")

        summary = {
            "kind": "table_tags",
            "drawings": merged_rows,
            "micro": _aggregate_tag_micro(merged_rows),
            "tag_options": TABLE_TAG_OPTIONS,
            "fewshot_enabled": fewshot_enabled,
            "fewshot_n": fewshot_n,
            "concurrency": new_sum.get("concurrency") or man.get("concurrency"),
            "drawing_timeout_sec": new_sum.get("drawing_timeout_sec"),
            "merged_rerun": True,
            "merged_rerun_n": len(selected),
        }
        _write_json(self._check_dir(check_id) / "summary.json", summary)
        failed = sum(1 for x in merged_rows if x.get("status") == "FAILED")
        status = (
            "DONE"
            if failed == 0
            else ("PARTIAL" if failed < len(merged_rows) else "FAILED")
        )
        self._update_manifest(
            check_id,
            status=status,
            progress={
                "done": len(merged_rows),
                "total": len(merged_rows),
                "current": "",
            },
            fewshot_enabled=fewshot_enabled,
            fewshot_n=fewshot_n,
            error_message="" if failed == 0 else f"{failed} 张失败",
            drawing_ids=list(order_ids) if order_ids else man.get("drawing_ids"),
        )

    def _rescore_one_drawing(
        self,
        check_id: str,
        dataset_id: str,
        drawing_id: str,
    ) -> Dict[str, Any]:
        """单图：保留 pred_tags，按最新 GT 重建 rows/score。"""
        did = drawing_id
        d_out = self._check_dir(check_id) / "drawings" / did
        meta = _read_json(d_out / "meta.json") or {"drawing_id": did}
        pred = _read_json(d_out / "pred_tags.json") or {}
        crop_source = str(meta.get("crop_source") or "gt_a")
        retag_mode = meta.get("retag_mode")

        has_pred = bool(pred.get("crops") or pred.get("tags_by_crop"))
        if not has_pred:
            # 无推理结果无法重打分：保留原状态
            return {
                "drawing_id": did,
                "status": meta.get("status") or "FAILED",
                "error": meta.get("error") or "无 pred_tags，无法刷新",
                "exact_n": int(meta.get("exact_n") or 0),
                "miss_n": 0,
                "wrong_n": 0,
                "scored_n": int(meta.get("scored_n") or 0),
                "retag_mode": retag_mode,
                "crop_source": crop_source,
            }

        page_size = (
            _coerce_wh(meta.get("page_size"))
            or _coerce_wh(pred.get("page_size"))
            or _coerce_wh((_read_json(d_out / "rows.json") or {}).get("target_size"))
        )
        if not page_size:
            for name in ("viz_page.png", "viz_page.jpg", "viz_page.jpeg", "viz_page.webp"):
                vp = d_out / name
                if vp.is_file():
                    wh = _image_wh(vp)
                    if wh[0] > 0 and wh[1] > 0:
                        page_size = wh
                    break

        pred_rows = _pred_rows_from_retag(pred, None)
        gt_a = self.datasets.read_gt_json(dataset_id, did, "layout.json")
        gt_t = self.datasets.read_gt_json(dataset_id, did, "table_tags.json")
        gt_present = isinstance(gt_t, dict) and bool(gt_t.get("crops"))

        if not gt_present:
            meta.update(
                {
                    "status": "skipped_no_gt",
                    "error": "无 GT-T",
                    "crop_source": crop_source,
                    "retag_mode": retag_mode,
                    "rescored_at": _utc_now(),
                }
            )
            _write_json(d_out / "meta.json", meta)
            return {
                "drawing_id": did,
                "status": "skipped_no_gt",
                "exact_n": 0,
                "miss_n": 0,
                "wrong_n": 0,
                "scored_n": 0,
                "retag_mode": retag_mode,
                "crop_source": crop_source,
                "fewshot_enabled": pred.get("fewshot_enabled"),
                "fewshot_n": pred.get("fewshot_n"),
            }

        try:
            rows = build_table_tag_editor_rows(
                gt_a if isinstance(gt_a, dict) else None,
                saved_doc=gt_t,
                pred_tag_rows=pred_rows,
                target_size=page_size,
            )
            raw_score = score_table_tags_from_editor_rows(rows, gt_source="saved")
            score = _score_with_aliases(raw_score)
            _write_json(d_out / "score.json", score)
            _write_json(
                d_out / "rows.json",
                {"rows": rows, "target_size": list(page_size) if page_size else None},
            )
            # 成功重打分：有 pred + 有 GT-T → DONE（含原先 FAILED/skipped 但现可评的）
            meta.update(
                {
                    "status": "DONE",
                    "error": "",
                    "scored_n": score.get("scored_n"),
                    "exact_n": score.get("exact_n"),
                    "page_size": list(page_size) if page_size else meta.get("page_size"),
                    "crop_source": crop_source,
                    "retag_mode": retag_mode,
                    "rescored_at": _utc_now(),
                }
            )
            _write_json(d_out / "meta.json", meta)
            return _drawing_result_from_score(
                drawing_id=did,
                status="DONE",
                score=score,
                retag_mode=retag_mode,
                crop_source=crop_source,
                fewshot_enabled=pred.get("fewshot_enabled"),
                fewshot_n=pred.get("fewshot_n"),
            )
        except Exception as e:  # noqa: BLE001
            logger.exception("rescore failed check=%s drawing=%s", check_id, did)
            meta.update({"status": "FAILED", "error": f"刷新打分失败: {e}", "rescored_at": _utc_now()})
            _write_json(d_out / "meta.json", meta)
            return {
                "drawing_id": did,
                "status": "FAILED",
                "error": str(e),
                "crop_source": crop_source,
                "retag_mode": retag_mode,
            }

    def _build_drawing_viz(
        self,
        *,
        source_run_id: str,
        drawing_id: str,
        rows: List[Dict[str, Any]],
        score: Dict[str, Any],
        bbox_src: Optional[Tuple[float, float]] = None,
        viz_page: Optional[Path] = None,
        check_id: str = "",
    ) -> Dict[str, Any]:
        """构造与溯源页 TraceViz 兼容的 stage view（图 + 框，按 exact/miss/wrong 着色）。

        rows 中 bbox 已在打分时缩放到 pred 页坐标（target_size）；此处再映到展示图尺寸。
        GT-A 模式下优先用与切片同源的 viz_page，避免与 Run stages 分辨率不一致导致框错位。
        """
        run_dir = self.runs_dir / source_run_id
        stage_dir = run_dir / "drawings" / drawing_id / "stages"
        image_asset = ""
        display = (0.0, 0.0)
        image_url = ""
        if viz_page is not None and viz_page.is_file():
            display = _image_wh(viz_page)
            if check_id:
                image_url = (
                    f"/api/node-checks/{check_id}/drawings/"
                    f"{drawing_id}/page-image"
                )
            image_asset = "viz_page"
        else:
            img_path = _find_stage_image(stage_dir) if stage_dir.is_dir() else None
            if img_path is not None:
                try:
                    image_asset = str(img_path.relative_to(stage_dir))
                except ValueError:
                    image_asset = img_path.name
                display = _image_wh(img_path)

        # bbox 源坐标系：target_size / meta.page_size → 与展示同源的 viz_page → 最后才回退 Run coord_meta
        # 切勿在 GT-A（有 viz_page、bbox 已在源图像素）时误用 Run layout 的更高分辨率 page_size，否则框会被错误缩小漂到角落。
        src = bbox_src
        if (not src or src[0] <= 0 or src[1] <= 0) and display[0] > 0 and display[1] > 0:
            if viz_page is not None and viz_page.is_file():
                src = display
        if not src or src[0] <= 0 or src[1] <= 0:
            coord = _load_coord_meta_from_run(run_dir, drawing_id) or {}
            ps = coord.get("page_size") or {}
            if ps.get("width") and ps.get("height"):
                src = (float(ps["width"]), float(ps["height"]))
        if display[0] <= 0 or display[1] <= 0:
            display = src if src and src[0] > 0 else (1.0, 1.0)
        if not src or src[0] <= 0:
            src = display

        by_id: Dict[str, Dict[str, Any]] = {}
        for inst in score.get("per_instance") or []:
            if isinstance(inst, dict) and inst.get("gt_crop_id"):
                by_id[str(inst["gt_crop_id"])] = inst

        overlay_items: List[Dict[str, Any]] = []
        viz_rows: List[Dict[str, Any]] = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            gid = str(r.get("gt_crop_id") or r.get("id") or "")
            if not gid:
                continue
            # rows.bbox 已在 pred 页坐标，不要再用 GT-A 尺寸当源
            bb = _scale_bbox(r.get("bbox") or [], src, display)
            if len(bb) < 4:
                continue
            inst = by_id.get(gid)
            verdict = _verdict_of(inst)
            gt_tags = list(r.get("tags") or [])
            pred_tags = list(r.get("prefill_tags") or [])
            if inst:
                # 优先用未 normalize 丢 tech 前的行字段；score 里 tech 已修好也可覆盖
                if inst.get("gt_tags"):
                    gt_tags = list(inst.get("gt_tags") or gt_tags)
                if inst.get("pred_tags"):
                    pred_tags = list(inst.get("pred_tags") or pred_tags)
            label_bits = "+".join(pred_tags) if pred_tags else gid
            overlay_items.append(
                {
                    "id": gid,
                    "label": label_bits,
                    "bbox": bb,
                    "kind": "table_tag",
                    "verdict": verdict,
                }
            )
            viz_rows.append(
                {
                    "id": gid,
                    "gt_crop_id": gid,
                    "region_type": r.get("region_type"),
                    "class_zh": r.get("class_zh"),
                    "bbox": bb,
                    "gt_tags": gt_tags,
                    "pred_tags": pred_tags,
                    "verdict": verdict,
                    "fixed_tag": bool(r.get("fixed_tag")),
                }
            )

        out = {
            "source_run_id": source_run_id,
            "drawing_id": drawing_id,
            "image_asset": image_asset,
            "page_size": {"width": display[0], "height": display[1]},
            "bbox_src": {"width": src[0], "height": src[1]},
            "overlay": {"items": overlay_items},
            "rows": viz_rows,
            "tag_options": TABLE_TAG_OPTIONS,
        }
        if image_url:
            out["_image_url"] = image_url
        return out

    def create_table_tags_check(
        self,
        *,
        source_run_id: str,
        drawing_ids: Optional[Sequence[str]] = None,
        crop_source: str = "gt_a",
    ) -> Dict[str, Any]:
        run_dir = self.runs_dir / source_run_id
        man_run = _read_json(run_dir / "manifest.json")
        if not man_run:
            raise KeyError(f"Run 不存在: {source_run_id}")
        dataset_id = str(man_run.get("dataset_id") or "")
        drawings = list(man_run.get("drawings") or [])
        want = {str(x) for x in (drawing_ids or []) if str(x).strip()}
        selected = []
        for d in drawings:
            if not isinstance(d, dict):
                continue
            did = str(d.get("drawing_id") or "")
            if not did:
                continue
            if want and did not in want:
                continue
            st = str(d.get("status") or "").upper()
            # 默认只跑 DONE/PARTIAL；显式指定 drawing_ids 时放宽（含 FAILED）
            if want:
                selected.append(d)
            elif st in ("DONE", "PARTIAL"):
                selected.append(d)
        if want:
            by_id = {str(d.get("drawing_id")): d for d in selected}
            selected = [by_id[i] for i in want if i in by_id]

        cs = str(crop_source or "gt_a").strip().lower()
        if cs not in ("gt_a", "pred"):
            raise ValueError("crop_source 仅支持 gt_a | pred")

        check_id = f"nc_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        check_dir = self._check_dir(check_id)
        check_dir.mkdir(parents=True, exist_ok=True)
        source_run_name = str(man_run.get("name") or "").strip() or source_run_id
        display_name = self.allocate_display_name(f"打标校验 · {source_run_name}")
        manifest = {
            "check_id": check_id,
            "kind": "table_tags",
            "kind_zh": "打标节点",
            "source_run_id": source_run_id,
            "source_run_name": source_run_name,
            "display_name": display_name,
            "dataset_id": dataset_id,
            "drawing_ids": [str(d.get("drawing_id")) for d in selected],
            "crop_source": cs,
            "status": "PENDING",
            "progress": {"done": 0, "total": len(selected), "current": ""},
            "fewshot_enabled": None,
            "fewshot_n": None,
            "created_at": _utc_now(),
            "updated_at": _utc_now(),
            "started_at": "",
            "finished_at": "",
            "duration_sec": None,
            "error_message": "",
        }
        _write_json(check_dir / "manifest.json", manifest)

        t = threading.Thread(
            target=self._run_table_tags_check,
            args=(check_id, source_run_id, dataset_id, selected, cs),
            daemon=True,
            name=f"node-check-{check_id}",
        )
        t.start()
        return manifest

    def _update_manifest(self, check_id: str, **kwargs: Any) -> None:
        with self._lock:
            path = self._check_dir(check_id) / "manifest.json"
            man = _read_json(path) or {}
            man.update(kwargs)
            man["updated_at"] = _utc_now()
            _write_json(path, man)

    def _process_one_drawing(
        self,
        *,
        check_id: str,
        source_run_id: str,
        dataset_id: str,
        entry: Dict[str, Any],
        crop_source: str = "gt_a",
    ) -> Dict[str, Any]:
        """单图：GT-A 或 Run 预测 crops → table-tag → IoU 对齐打分 → 落盘。"""
        run_dir = self.runs_dir / source_run_id
        did = str(entry.get("drawing_id") or "")
        d_out = self._check_dir(check_id) / "drawings" / did
        d_out.mkdir(parents=True, exist_ok=True)
        # 立刻落盘 RUNNING，避免挂死后仍显示上一轮 DONE，进度「当前」误导
        http_to = max(60.0, float(self.drawing_timeout_sec) - 30.0)
        meta: Dict[str, Any] = {
            "drawing_id": did,
            "status": "RUNNING",
            "crop_source": crop_source,
            "started_at": _utc_now(),
            "http_timeout_sec": http_to,
        }
        _write_json(d_out / "meta.json", meta)
        try:
            job_id = _pick_gateway_job_id(entry, run_dir, did)
            coord_meta = _load_coord_meta_from_run(run_dir, did)
            retag: Dict[str, Any] = {}
            retag_mode = "vlm_job"
            err_hints: List[str] = []
            cs = str(crop_source or "gt_a").strip().lower()

            if cs == "gt_a":
                gt_a_pre = self.datasets.read_gt_json(dataset_id, did, "layout.json")
                if not isinstance(gt_a_pre, dict):
                    raise ValueError("无 GT-A（layout.json），无法按真值框切片打标")
                # 优先用数据集源图（与 GT-A 同分辨率）
                ds_root = self.datasets._root(dataset_id)
                dmeta = next(
                    (
                        d
                        for d in (self.datasets.get_dataset(dataset_id).get("drawings") or [])
                        if isinstance(d, dict) and str(d.get("drawing_id")) == did
                    ),
                    {"drawing_id": did},
                )
                src_img = self.datasets.resolve_source(ds_root, dmeta)
                if src_img is None:
                    # 回退 Run inputs
                    stage_dir = run_dir / "drawings" / did / "stages"
                    src_img = _find_stage_image(stage_dir) if stage_dir.is_dir() else None
                if src_img is None:
                    raise FileNotFoundError(f"找不到图纸源图: {did}")
                page_dir = _materialize_gt_a_stage2(
                    image_path=src_img,
                    gt_a=gt_a_pre,
                    out_root=d_out / "gt_a_crops",
                )
                # 与切片同源的底图，供可视化对齐（避免 Run stages 分辨率不一致）
                try:
                    shutil.copy2(src_img, d_out / "viz_page.png")
                except Exception:
                    pass
                # 切片坐标系 = 源图像素；必须写入 page_size，避免可视化回退到 Run coord_meta 错分辨率
                page_wh = _image_wh(src_img)
                retag = self.gateway.table_tag_dir(str(page_dir), timeout_sec=http_to)
                retag_mode = "vlm_gt_a"
                job_id = job_id or ""
                if page_wh[0] > 0 and page_wh[1] > 0:
                    retag = dict(retag)
                    retag.setdefault(
                        "page_size",
                        {"width": page_wh[0], "height": page_wh[1]},
                    )
                    # 补全 crops 上的 page_width/height，供 _pred_page_size 使用
                    crops_fix = []
                    for c in retag.get("crops") or []:
                        if not isinstance(c, dict):
                            continue
                        cc = dict(c)
                        cc.setdefault("page_width", page_wh[0])
                        cc.setdefault("page_height", page_wh[1])
                        crops_fix.append(cc)
                    if crops_fix:
                        retag["crops"] = crops_fix
            else:
                if job_id:
                    try:
                        retag = self.gateway.table_tag(job_id, timeout_sec=http_to)
                        retag_mode = "vlm_job"
                    except FileNotFoundError as e:
                        err_hints.append(str(e))
                        retag = {}
                    except Exception as e:
                        err_hints.append(f"job table-tag: {e}")
                        retag = {}

                if not (retag.get("crops") or retag.get("tags_by_crop")):
                    dirs = _resolve_text_coord_dirs(run_dir, did)
                    for d in dirs:
                        try:
                            retag = self.gateway.table_tag_dir(str(d), timeout_sec=http_to)
                            retag_mode = "vlm_text_coord_dir"
                            job_id = job_id or ""
                            break
                        except Exception as e:
                            err_hints.append(f"dir {d}: {e}")
                            retag = {}

                if not (retag.get("crops") or retag.get("tags_by_crop")):
                    fb = _retag_from_coord_meta(coord_meta)
                    if fb.get("crops") or fb.get("tags_by_crop"):
                        retag = fb
                        retag_mode = "coord_meta_fallback"
                    else:
                        hint = "；".join(err_hints[:3]) if err_hints else "无可用 crops"
                        raise ValueError(
                            "无法打标：gateway job 与 text_coord 产物均不可用，"
                            f"且 Run 内无 coord_meta tags。{hint}。"
                            "请对该 Run 保留 parse 产物或重新跑文本解析后再校验；"
                            "或改用 crop_source=gt_a（按 GT-A 真值框切片）。"
                        )

            pred_rows = _pred_rows_from_retag(retag, coord_meta if cs != "gt_a" else None)
            # 关键：GT-A 标注分辨率常与 pred page_xyxy（text_coord 页图）不一致，
            # 必须把 GT 框缩放到 pred 页尺寸再 IoU，否则 prefill 全空 → 打成「杂质/其它」。
            page_size = _pred_page_size(retag, coord_meta if cs != "gt_a" else None)
            if (not page_size) and isinstance(retag.get("page_size"), dict):
                ps = retag["page_size"]
                if ps.get("width") and ps.get("height"):
                    page_size = (float(ps["width"]), float(ps["height"]))
            if (not page_size) and cs == "gt_a":
                viz_p = d_out / "viz_page.png"
                wh = _image_wh(viz_p) if viz_p.is_file() else (0.0, 0.0)
                if wh[0] > 0 and wh[1] > 0:
                    page_size = wh
            gt_a = self.datasets.read_gt_json(dataset_id, did, "layout.json")
            gt_t = self.datasets.read_gt_json(dataset_id, did, "table_tags.json")
            gt_present = isinstance(gt_t, dict) and bool(gt_t.get("crops"))
            if not gt_present:
                meta.update({
                    "status": "skipped_no_gt",
                    "error": "无 GT-T",
                    "retag_mode": retag_mode,
                    "crop_source": cs,
                })
                _write_json(
                    d_out / "pred_tags.json",
                    {
                        "tags_by_crop": retag.get("tags_by_crop") or {},
                        "crops": retag.get("crops") or pred_rows,
                        "retag_mode": retag_mode,
                        "crop_source": cs,
                    },
                )
                _write_json(d_out / "meta.json", meta)
                return {
                    "drawing_id": did,
                    "status": "skipped_no_gt",
                    "exact_n": 0,
                    "miss_n": 0,
                    "wrong_n": 0,
                    "scored_n": 0,
                    "fewshot_enabled": retag.get("fewshot_enabled"),
                    "fewshot_n": retag.get("fewshot_n"),
                    "retag_mode": retag_mode,
                    "crop_source": cs,
                }

            rows = build_table_tag_editor_rows(
                gt_a if isinstance(gt_a, dict) else None,
                saved_doc=gt_t,
                pred_tag_rows=pred_rows,
                target_size=page_size,
            )
            raw_score = score_table_tags_from_editor_rows(rows, gt_source="saved")
            score = _score_with_aliases(raw_score)
            _write_json(
                d_out / "pred_tags.json",
                {
                    "job_id": job_id,
                    "tags_by_crop": retag.get("tags_by_crop") or {},
                    "crops": retag.get("crops") or [],
                    "wall_sec": retag.get("wall_sec"),
                    "page_size": {"width": page_size[0], "height": page_size[1]} if page_size else None,
                    "retag_mode": retag_mode,
                    "crop_source": cs,
                },
            )
            _write_json(d_out / "score.json", score)
            _write_json(
                d_out / "rows.json",
                {"rows": rows, "target_size": list(page_size) if page_size else None},
            )
            meta.update(
                {
                    "status": "DONE",
                    "job_id": job_id,
                    "wall_sec": retag.get("wall_sec"),
                    "scored_n": score.get("scored_n"),
                    "exact_n": score.get("exact_n"),
                    "page_size": list(page_size) if page_size else None,
                    "retag_mode": retag_mode,
                    "crop_source": cs,
                }
            )
            _write_json(d_out / "meta.json", meta)
            return _drawing_result_from_score(
                drawing_id=did,
                status="DONE",
                score=score,
                retag_mode=retag_mode,
                crop_source=cs,
                fewshot_enabled=retag.get("fewshot_enabled"),
                fewshot_n=retag.get("fewshot_n"),
            )
        except Exception as e:
            logger.exception("node_check drawing failed check=%s drawing=%s", check_id, did)
            meta.update({"status": "FAILED", "error": str(e)})
            _write_json(d_out / "meta.json", meta)
            return {"drawing_id": did, "status": "FAILED", "error": str(e), "crop_source": crop_source}

    def _run_table_tags_check(
        self,
        check_id: str,
        source_run_id: str,
        dataset_id: str,
        selected: List[Dict[str, Any]],
        crop_source: str = "gt_a",
    ) -> None:
        started_at = _utc_now()
        self._update_manifest(
            check_id,
            status="RUNNING",
            concurrency=self.concurrency,
            progress={"done": 0, "total": len(selected), "current": ""},
            started_at=started_at,
            finished_at="",
            duration_sec=None,
            crop_source=crop_source,
        )
        order = [str(e.get("drawing_id") or "") for e in selected]
        results_by_id: Dict[str, Dict[str, Any]] = {}
        done_n = 0
        fewshot_enabled = None
        fewshot_n = None
        workers = min(self.concurrency, max(1, len(selected)))
        drawing_timeout = float(self.drawing_timeout_sec)
        started_at_by_did: Dict[str, float] = {}
        start_lock = threading.Lock()

        def _on_one(entry: Dict[str, Any]) -> Dict[str, Any]:
            did = str(entry.get("drawing_id") or "")
            with start_lock:
                started_at_by_did[did] = time.time()
            return self._process_one_drawing(
                check_id=check_id,
                source_run_id=source_run_id,
                dataset_id=dataset_id,
                entry=entry,
                crop_source=crop_source,
            )

        pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix=f"nc-{check_id[:8]}")
        try:
            futs: Dict[Future, Dict[str, Any]] = {pool.submit(_on_one, e): e for e in selected}
            pending: Set[Future] = set(futs)
            last_progress_at = time.time()

            def _record(row: Dict[str, Any]) -> None:
                nonlocal done_n, fewshot_enabled, fewshot_n, last_progress_at
                did = str(row.get("drawing_id") or "")
                if not did or did in results_by_id:
                    return
                results_by_id[did] = row
                if row.get("fewshot_enabled") is not None:
                    fewshot_enabled = row.get("fewshot_enabled")
                if row.get("fewshot_n") is not None:
                    fewshot_n = row.get("fewshot_n")
                done_n += 1
                last_progress_at = time.time()
                inflight = [
                    str(futs[f].get("drawing_id") or "")
                    for f in pending
                    if f in futs and str(futs[f].get("drawing_id") or "") not in results_by_id
                ]
                self._update_manifest(
                    check_id,
                    progress={
                        "done": done_n,
                        "total": len(selected),
                        "current": (inflight[0] if inflight else did),
                        "pending": inflight[:12],
                        "concurrency": workers,
                    },
                )

            def _fail_timeout(did: str, waited: float) -> None:
                err = f"单图超时（>{drawing_timeout:.0f}s，已等 {waited:.0f}s）"
                d_out = self._check_dir(check_id) / "drawings" / did
                d_out.mkdir(parents=True, exist_ok=True)
                meta_path = d_out / "meta.json"
                prev = _read_json(meta_path) or {}
                # 强制覆盖：挂起中可能仍残留上一轮 DONE，不写 FAILED 会导致表象「已完成却卡进度」
                _write_json(
                    meta_path,
                    {
                        **prev,
                        "drawing_id": did,
                        "status": "FAILED",
                        "error": err,
                        "crop_source": crop_source,
                        "timed_out": True,
                        "timed_out_at": _utc_now(),
                    },
                )
                _record(
                    {
                        "drawing_id": did,
                        "status": "FAILED",
                        "error": err,
                        "crop_source": crop_source,
                    }
                )

            while pending:
                done, pending = wait(pending, timeout=5.0, return_when=FIRST_COMPLETED)
                for fut in done:
                    entry = futs[fut]
                    did = str(entry.get("drawing_id") or "")
                    try:
                        row = fut.result()
                    except Exception as e:  # noqa: BLE001
                        logger.exception(
                            "node_check future failed check=%s drawing=%s", check_id, did
                        )
                        row = {
                            "drawing_id": did,
                            "status": "FAILED",
                            "error": str(e),
                            "crop_source": crop_source,
                        }
                    _record(row if isinstance(row, dict) else {"drawing_id": did, "status": "FAILED"})

                if not pending:
                    break
                now = time.time()
                # 单图：已开始执行且超过 drawing_timeout
                for fut in list(pending):
                    entry = futs[fut]
                    did = str(entry.get("drawing_id") or "")
                    if did in results_by_id:
                        pending.discard(fut)
                        continue
                    t0 = started_at_by_did.get(did)
                    if t0 is None:
                        continue
                    waited = now - t0
                    if waited >= drawing_timeout:
                        logger.error(
                            "node_check drawing timeout check=%s drawing=%s waited=%.1fs",
                            check_id,
                            did,
                            waited,
                        )
                        _fail_timeout(did, waited)
                        pending.discard(fut)

                # 全局停滞：最后一张更短兜底（避免 HTTP 半关闭导致再干等整段 timeout）
                stall_limit = drawing_timeout
                if len(pending) == 1:
                    stall_limit = min(drawing_timeout, max(90.0, drawing_timeout * 0.5))
                if pending and (now - last_progress_at) >= stall_limit:
                    stall = now - last_progress_at
                    logger.error(
                        "node_check stall timeout check=%s pending=%s stall=%.1fs limit=%.1fs",
                        check_id,
                        len(pending),
                        stall,
                        stall_limit,
                    )
                    for fut in list(pending):
                        entry = futs[fut]
                        did = str(entry.get("drawing_id") or "")
                        if did not in results_by_id:
                            _fail_timeout(did, stall)
                        pending.discard(fut)
                    break
        finally:
            # 不阻塞：超时图对应线程可能仍在跑 VLM，但校验任务必须收尾
            pool.shutdown(wait=False, cancel_futures=True)

        # 兜底：仍未回写的图纸标 FAILED（例如未开始就被 cancel）
        for e in selected:
            did = str(e.get("drawing_id") or "")
            if did and did not in results_by_id:
                err = f"单图超时或未完成（>{drawing_timeout:.0f}s）"
                d_out = self._check_dir(check_id) / "drawings" / did
                d_out.mkdir(parents=True, exist_ok=True)
                meta_path = d_out / "meta.json"
                prev = _read_json(meta_path) or {}
                if str(prev.get("status") or "").upper() not in ("DONE", "FAILED", "SKIPPED_NO_GT"):
                    _write_json(
                        meta_path,
                        {
                            **prev,
                            "drawing_id": did,
                            "status": "FAILED",
                            "error": err,
                            "crop_source": crop_source,
                        },
                    )
                results_by_id[did] = {
                    "drawing_id": did,
                    "status": "FAILED",
                    "error": err,
                    "crop_source": crop_source,
                }
                done_n += 1

        per_drawing = [results_by_id[i] for i in order if i in results_by_id]
        # 去掉内部 fewshot 字段（保留在 summary 顶层）
        slim = []
        for r in per_drawing:
            slim.append({k: v for k, v in r.items() if k not in ("fewshot_enabled", "fewshot_n")})

        summary = {
            "kind": "table_tags",
            "drawings": slim,
            "micro": _aggregate_tag_micro(slim),
            "tag_options": TABLE_TAG_OPTIONS,
            "fewshot_enabled": fewshot_enabled,
            "fewshot_n": fewshot_n,
            "concurrency": workers,
            "drawing_timeout_sec": drawing_timeout,
        }
        _write_json(self._check_dir(check_id) / "summary.json", summary)
        failed = sum(1 for x in slim if x.get("status") == "FAILED")
        status = "DONE" if failed == 0 else ("PARTIAL" if failed < len(slim) else "FAILED")
        finished_at = _utc_now()
        duration_sec = _duration_sec_between(started_at, finished_at)
        self._update_manifest(
            check_id,
            status=status,
            progress={"done": len(selected), "total": len(selected), "current": ""},
            fewshot_enabled=fewshot_enabled,
            fewshot_n=fewshot_n,
            concurrency=workers,
            error_message="" if failed == 0 else f"{failed} 张失败",
            finished_at=finished_at,
            duration_sec=duration_sec,
        )

    # ─── 结构化节点（GT-E / text_fields）：GT-A + GT-T → OCR+Stage4b → vs GT-E ───

    def create_text_fields_check(
        self,
        *,
        source_run_id: str,
        drawing_ids: Optional[Sequence[str]] = None,
        crop_source: str = "gt_a",
    ) -> Dict[str, Any]:
        """PDF 文本轨结构化旁路：强制消费 GT-A 框 + GT-T 标签，不对齐 Run 推理中间结果。"""
        run_dir = self.runs_dir / source_run_id
        man_run = _read_json(run_dir / "manifest.json")
        if not man_run:
            raise KeyError(f"Run 不存在: {source_run_id}")
        dataset_id = str(man_run.get("dataset_id") or "")
        drawings = list(man_run.get("drawings") or [])
        want = {str(x) for x in (drawing_ids or []) if str(x).strip()}
        selected = []
        for d in drawings:
            if not isinstance(d, dict):
                continue
            did = str(d.get("drawing_id") or "")
            if not did:
                continue
            if want and did not in want:
                continue
            st = str(d.get("status") or "").upper()
            if want:
                selected.append(d)
            elif st in ("DONE", "PARTIAL"):
                selected.append(d)
        if want:
            by_id = {str(d.get("drawing_id")): d for d in selected}
            selected = [by_id[i] for i in want if i in by_id]

        cs = str(crop_source or "gt_a").strip().lower()
        if cs != "gt_a":
            raise ValueError("结构化节点仅支持 crop_source=gt_a（消费版面/打标真值，不用推理中间结果）")

        check_id = f"nc_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        check_dir = self._check_dir(check_id)
        check_dir.mkdir(parents=True, exist_ok=True)
        source_run_name = str(man_run.get("name") or "").strip() or source_run_id
        display_name = self.allocate_display_name(f"结构化校验 · {source_run_name}")
        manifest = {
            "check_id": check_id,
            "kind": "text_fields",
            "kind_zh": "结构化节点",
            "source_run_id": source_run_id,
            "source_run_name": source_run_name,
            "display_name": display_name,
            "dataset_id": dataset_id,
            "drawing_ids": [str(d.get("drawing_id")) for d in selected],
            "crop_source": "gt_a",
            "track": "pdf_text",
            "status": "PENDING",
            "progress": {"done": 0, "total": len(selected), "current": ""},
            "created_at": _utc_now(),
            "updated_at": _utc_now(),
            "started_at": "",
            "finished_at": "",
            "duration_sec": None,
            "error_message": "",
        }
        _write_json(check_dir / "manifest.json", manifest)

        t = threading.Thread(
            target=self._run_text_fields_check,
            args=(check_id, source_run_id, dataset_id, selected),
            daemon=True,
            name=f"node-check-{check_id}",
        )
        t.start()
        return manifest

    def _rescore_text_fields_check(self, check_id: str, man: Dict[str, Any]) -> Dict[str, Any]:
        d = self._check_dir(check_id)
        dataset_id = str(man.get("dataset_id") or "")
        source_run_id = str(man.get("source_run_id") or "")
        if not dataset_id and source_run_id:
            run_man = _read_json(self.runs_dir / source_run_id / "manifest.json") or {}
            dataset_id = str(run_man.get("dataset_id") or "")
        if not dataset_id:
            raise ValueError("无法解析 dataset_id，无法加载最新真值")

        order = [str(x) for x in (man.get("drawing_ids") or []) if str(x).strip()]
        drawings_root = d / "drawings"
        if not order and drawings_root.is_dir():
            order = sorted(p.name for p in drawings_root.iterdir() if p.is_dir())

        results_by_id: Dict[str, Dict[str, Any]] = {}
        for did in order:
            results_by_id[did] = self._rescore_one_text_fields_drawing(check_id, dataset_id, did)

        per_drawing = [results_by_id[i] for i in order if i in results_by_id]
        prev_sum = _read_json(d / "summary.json") or {}
        summary = {
            "kind": "text_fields",
            "drawings": per_drawing,
            "micro": _aggregate_fields_micro(per_drawing),
            "concurrency": prev_sum.get("concurrency") or man.get("concurrency"),
            "drawing_timeout_sec": prev_sum.get("drawing_timeout_sec"),
            "rescored_at": _utc_now(),
        }
        _write_json(d / "summary.json", summary)
        failed = sum(1 for x in per_drawing if str(x.get("status") or "").upper() == "FAILED")
        status = "DONE" if failed == 0 else ("PARTIAL" if failed < len(per_drawing) else "FAILED")
        self._update_manifest(
            check_id,
            status=status,
            dataset_id=dataset_id,
            error_message="" if failed == 0 else f"{failed} 张失败",
            rescored_at=_utc_now(),
        )
        return self.get_check(check_id)

    def _rescore_one_text_fields_drawing(
        self, check_id: str, dataset_id: str, drawing_id: str
    ) -> Dict[str, Any]:
        d_out = self._check_dir(check_id) / "drawings" / drawing_id
        meta = _read_json(d_out / "meta.json") or {"drawing_id": drawing_id}
        pred_doc = _read_json(d_out / "pred_fields.json") or {}
        pred_areas = pred_doc.get("text_areas") or pred_doc.get("merged") or {}
        try:
            # 结构化抽取依赖 GT-A + GT-T；缺打标真值时不能按「空推理 vs GT-E」刷成 DONE 0%
            gt_t = self.datasets.read_gt_json(dataset_id, drawing_id, "table_tags.json")
            if not isinstance(gt_t, dict) or not gt_t.get("crops"):
                err = "无 GT-T（缺 table_tags.json / 裁片打标，无法抽取）"
                meta.update(
                    {
                        "status": "skipped_no_gt",
                        "error": err,
                        "has_gt": False,
                        "rescored_at": _utc_now(),
                    }
                )
                _write_json(d_out / "meta.json", meta)
                return {
                    "drawing_id": drawing_id,
                    "status": "skipped_no_gt",
                    "has_gt": False,
                    "error": err,
                    "crop_source": "gt_a",
                }

            gt_e = self.datasets.read_gt_json(dataset_id, drawing_id, "text_fields.json")
            if not isinstance(gt_e, dict):
                meta.update({"status": "skipped_no_gt", "error": "无 GT-E", "rescored_at": _utc_now()})
                _write_json(d_out / "meta.json", meta)
                return {
                    "drawing_id": drawing_id,
                    "status": "skipped_no_gt",
                    "has_gt": False,
                    "error": "无 GT-E",
                    "crop_source": "gt_a",
                }
            gt_norm = normalize_gt_e_payload(gt_e, drawing_id=drawing_id)
            score = score_gt_e_areas(gt_norm, pred_areas if isinstance(pred_areas, dict) else {}, gt_source="saved")
            _write_fields_score(d_out / "score.json", score)
            row = _fields_drawing_row_from_score(drawing_id=drawing_id, status="DONE", score=score)
            meta.update(
                {
                    "status": "DONE",
                    "has_gt": True,
                    "error": "",
                    "tp": row["tp"],
                    "fp": row["fp"],
                    "fn": row["fn"],
                    "precision": row["precision"],
                    "recall": row["recall"],
                    "f1": row["f1"],
                    "rescored_at": _utc_now(),
                }
            )
            _write_json(d_out / "meta.json", meta)
            return row
        except Exception as e:
            logger.exception("rescore text_fields failed check=%s drawing=%s", check_id, drawing_id)
            meta.update({"status": "FAILED", "error": f"刷新打分失败: {e}", "rescored_at": _utc_now()})
            _write_json(d_out / "meta.json", meta)
            return {
                "drawing_id": drawing_id,
                "status": "FAILED",
                "error": str(e),
                "has_gt": False,
                "crop_source": "gt_a",
            }

    def _process_one_text_fields_drawing(
        self,
        *,
        check_id: str,
        source_run_id: str,
        dataset_id: str,
        entry: Dict[str, Any],
    ) -> Dict[str, Any]:
        """单图：GT-A 切片 + GT-T 标签 → table-extract → vs GT-E。"""
        run_dir = self.runs_dir / source_run_id
        did = str(entry.get("drawing_id") or "")
        d_out = self._check_dir(check_id) / "drawings" / did
        d_out.mkdir(parents=True, exist_ok=True)
        http_to = max(60.0, float(self.drawing_timeout_sec) - 30.0)
        meta: Dict[str, Any] = {
            "drawing_id": did,
            "status": "RUNNING",
            "crop_source": "gt_a",
            "extract_mode": "gt_a_gt_t",
            "started_at": _utc_now(),
            "http_timeout_sec": http_to,
        }
        _write_json(d_out / "meta.json", meta)
        try:
            gt_a = self.datasets.read_gt_json(dataset_id, did, "layout.json")
            if not isinstance(gt_a, dict):
                raise ValueError("无 GT-A（layout.json），无法按真值框切片")
            gt_t = self.datasets.read_gt_json(dataset_id, did, "table_tags.json")
            if not isinstance(gt_t, dict) or not gt_t.get("crops"):
                err = "无 GT-T（缺 table_tags.json / 裁片打标，无法抽取）"
                meta.update({"status": "skipped_no_gt", "error": err, "has_gt": False})
                _write_json(d_out / "meta.json", meta)
                return {
                    "drawing_id": did,
                    "status": "skipped_no_gt",
                    "has_gt": False,
                    "error": err,
                    "crop_source": "gt_a",
                }
            gt_e = self.datasets.read_gt_json(dataset_id, did, "text_fields.json")
            if not isinstance(gt_e, dict):
                meta.update({"status": "skipped_no_gt", "error": "无 GT-E（缺 text_fields.json）", "has_gt": False})
                _write_json(d_out / "meta.json", meta)
                return {
                    "drawing_id": did,
                    "status": "skipped_no_gt",
                    "has_gt": False,
                    "error": "无 GT-E（缺 text_fields.json）",
                    "crop_source": "gt_a",
                }

            ds_root = self.datasets._root(dataset_id)
            dmeta = next(
                (
                    d
                    for d in (self.datasets.get_dataset(dataset_id).get("drawings") or [])
                    if isinstance(d, dict) and str(d.get("drawing_id")) == did
                ),
                {"drawing_id": did},
            )
            src_img = self.datasets.resolve_source(ds_root, dmeta)
            if src_img is None:
                stage_dir = run_dir / "drawings" / did / "stages"
                src_img = _find_stage_image(stage_dir) if stage_dir.is_dir() else None
            if src_img is None:
                raise FileNotFoundError(f"找不到图纸源图: {did}")

            page_dir = _materialize_gt_a_stage2(
                image_path=src_img,
                gt_a=gt_a,
                out_root=d_out / "gt_a_crops",
            )
            try:
                shutil.copy2(src_img, d_out / "viz_page.png")
            except Exception:
                pass

            tags_by_crop = _tags_by_crop_from_gt_t(page_dir, gt_t)
            extract = self.gateway.table_extract_dir(
                str(page_dir),
                tags_by_crop=tags_by_crop,
                timeout_sec=http_to,
            )
            pred_areas = extract.get("text_areas") or extract.get("merged") or {}
            if not isinstance(pred_areas, dict):
                pred_areas = {}

            # 全部 crop 抽取失败（如网关 403）时标 FAILED，避免「空图却 DONE」
            merged_blob = extract.get("merged") if isinstance(extract.get("merged"), dict) else {}
            sources = merged_blob.get("sources") if isinstance(merged_blob.get("sources"), list) else []
            extract_errs = [
                str(s.get("error") or "").strip()
                for s in sources
                if isinstance(s, dict) and str(s.get("error") or "").strip()
            ]
            all_crops_failed = bool(sources) and len(extract_errs) >= len(sources)

            gt_norm = normalize_gt_e_payload(gt_e, drawing_id=did)
            score = score_gt_e_areas(gt_norm, pred_areas, gt_source="saved")

            page_wh = _image_wh(src_img)
            _write_json(
                d_out / "pred_fields.json",
                {
                    "tags_by_crop": tags_by_crop,
                    "text_areas": pred_areas,
                    "merged": extract.get("merged") or {},
                    "wall_sec": extract.get("wall_sec"),
                    "extract_mode": "gt_a_gt_t",
                    "crop_source": "gt_a",
                    "page_size": {"width": page_wh[0], "height": page_wh[1]} if page_wh[0] else None,
                },
            )
            _write_fields_score(d_out / "score.json", score)
            status = "FAILED" if all_crops_failed else "DONE"
            row = _fields_drawing_row_from_score(drawing_id=did, status=status, score=score)
            if all_crops_failed:
                row["error"] = extract_errs[0][:240]
                row["has_gt"] = True
            meta.update(
                {
                    "status": status,
                    "has_gt": True,
                    "wall_sec": extract.get("wall_sec"),
                    "tp": row["tp"],
                    "fp": row["fp"],
                    "fn": row["fn"],
                    "precision": row["precision"],
                    "recall": row["recall"],
                    "f1": row["f1"],
                    "page_size": list(page_wh) if page_wh[0] else None,
                    "extract_mode": "gt_a_gt_t",
                    "crop_source": "gt_a",
                    "tags_n": len(tags_by_crop),
                    "error": (extract_errs[0][:240] if all_crops_failed else ""),
                }
            )
            _write_json(d_out / "meta.json", meta)
            return row
        except Exception as e:
            logger.exception("node_check text_fields failed check=%s drawing=%s", check_id, did)
            meta.update({"status": "FAILED", "error": str(e)})
            _write_json(d_out / "meta.json", meta)
            return {
                "drawing_id": did,
                "status": "FAILED",
                "error": str(e),
                "has_gt": False,
                "crop_source": "gt_a",
            }

    def _run_text_fields_check(
        self,
        check_id: str,
        source_run_id: str,
        dataset_id: str,
        selected: List[Dict[str, Any]],
    ) -> None:
        started_at = _utc_now()
        self._update_manifest(
            check_id,
            status="RUNNING",
            concurrency=self.concurrency,
            progress={"done": 0, "total": len(selected), "current": ""},
            started_at=started_at,
            finished_at="",
            duration_sec=None,
            crop_source="gt_a",
        )
        order = [str(e.get("drawing_id") or "") for e in selected]
        results_by_id: Dict[str, Dict[str, Any]] = {}
        done_n = 0
        # 结构化：入 ARQ 后并发 ≈ text-extract worker_processes
        workers = min(resolve_text_fields_concurrency(1), max(1, len(selected)))
        drawing_timeout = float(self.drawing_timeout_sec)
        started_at_by_did: Dict[str, float] = {}
        start_lock = threading.Lock()

        def _on_one(entry: Dict[str, Any]) -> Dict[str, Any]:
            did = str(entry.get("drawing_id") or "")
            with start_lock:
                started_at_by_did[did] = time.time()
            return self._process_one_text_fields_drawing(
                check_id=check_id,
                source_run_id=source_run_id,
                dataset_id=dataset_id,
                entry=entry,
            )

        pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix=f"nc-tf-{check_id[:8]}")
        try:
            futs: Dict[Future, Dict[str, Any]] = {pool.submit(_on_one, e): e for e in selected}
            pending: Set[Future] = set(futs)
            last_progress_at = time.time()

            def _record(row: Dict[str, Any]) -> None:
                nonlocal done_n, last_progress_at
                did = str(row.get("drawing_id") or "")
                if not did or did in results_by_id:
                    return
                results_by_id[did] = row
                done_n += 1
                last_progress_at = time.time()
                inflight = [
                    str(futs[f].get("drawing_id") or "")
                    for f in pending
                    if f in futs and str(futs[f].get("drawing_id") or "") not in results_by_id
                ]
                self._update_manifest(
                    check_id,
                    progress={
                        "done": done_n,
                        "total": len(selected),
                        "current": (inflight[0] if inflight else did),
                        "pending": inflight[:12],
                        "concurrency": workers,
                    },
                )

            def _fail_timeout(did: str, waited: float) -> None:
                err = f"单图超时（>{drawing_timeout:.0f}s，已等 {waited:.0f}s）"
                d_out = self._check_dir(check_id) / "drawings" / did
                d_out.mkdir(parents=True, exist_ok=True)
                meta_path = d_out / "meta.json"
                prev = _read_json(meta_path) or {}
                _write_json(
                    meta_path,
                    {
                        **prev,
                        "drawing_id": did,
                        "status": "FAILED",
                        "error": err,
                        "crop_source": "gt_a",
                        "timed_out": True,
                        "timed_out_at": _utc_now(),
                    },
                )
                _record(
                    {
                        "drawing_id": did,
                        "status": "FAILED",
                        "error": err,
                        "has_gt": False,
                        "crop_source": "gt_a",
                    }
                )

            while pending:
                done, pending = wait(pending, timeout=5.0, return_when=FIRST_COMPLETED)
                for fut in done:
                    entry = futs[fut]
                    did = str(entry.get("drawing_id") or "")
                    try:
                        row = fut.result()
                    except Exception as e:  # noqa: BLE001
                        logger.exception(
                            "node_check text_fields future failed check=%s drawing=%s",
                            check_id,
                            did,
                        )
                        row = {
                            "drawing_id": did,
                            "status": "FAILED",
                            "error": str(e),
                            "has_gt": False,
                            "crop_source": "gt_a",
                        }
                    _record(row if isinstance(row, dict) else {"drawing_id": did, "status": "FAILED"})

                if not pending:
                    break
                now = time.time()
                for fut in list(pending):
                    entry = futs[fut]
                    did = str(entry.get("drawing_id") or "")
                    if did in results_by_id:
                        pending.discard(fut)
                        continue
                    t0 = started_at_by_did.get(did)
                    if t0 is None:
                        continue
                    waited = now - t0
                    if waited >= drawing_timeout:
                        logger.error(
                            "node_check text_fields timeout check=%s drawing=%s waited=%.1fs",
                            check_id,
                            did,
                            waited,
                        )
                        _fail_timeout(did, waited)
                        pending.discard(fut)

                stall_limit = drawing_timeout
                if len(pending) == 1:
                    stall_limit = min(drawing_timeout, max(90.0, drawing_timeout * 0.5))
                if pending and (now - last_progress_at) >= stall_limit:
                    stall = now - last_progress_at
                    logger.error(
                        "node_check text_fields stall check=%s pending=%s stall=%.1fs",
                        check_id,
                        len(pending),
                        stall,
                    )
                    for fut in list(pending):
                        entry = futs[fut]
                        did = str(entry.get("drawing_id") or "")
                        if did not in results_by_id:
                            _fail_timeout(did, stall)
                        pending.discard(fut)
                    break
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

        for e in selected:
            did = str(e.get("drawing_id") or "")
            if did and did not in results_by_id:
                err = f"单图超时或未完成（>{drawing_timeout:.0f}s）"
                d_out = self._check_dir(check_id) / "drawings" / did
                d_out.mkdir(parents=True, exist_ok=True)
                meta_path = d_out / "meta.json"
                prev = _read_json(meta_path) or {}
                if str(prev.get("status") or "").upper() not in ("DONE", "FAILED", "SKIPPED_NO_GT"):
                    _write_json(
                        meta_path,
                        {
                            **prev,
                            "drawing_id": did,
                            "status": "FAILED",
                            "error": err,
                            "crop_source": "gt_a",
                        },
                    )
                results_by_id[did] = {
                    "drawing_id": did,
                    "status": "FAILED",
                    "error": err,
                    "has_gt": False,
                    "crop_source": "gt_a",
                }

        per_drawing = [results_by_id[i] for i in order if i in results_by_id]
        summary = {
            "kind": "text_fields",
            "drawings": per_drawing,
            "micro": _aggregate_fields_micro(per_drawing),
            "concurrency": workers,
            "drawing_timeout_sec": drawing_timeout,
            "track": "pdf_text",
        }
        _write_json(self._check_dir(check_id) / "summary.json", summary)
        failed = sum(1 for x in per_drawing if x.get("status") == "FAILED")
        status = "DONE" if failed == 0 else ("PARTIAL" if failed < len(per_drawing) else "FAILED")
        finished_at = _utc_now()
        duration_sec = _duration_sec_between(started_at, finished_at)
        self._update_manifest(
            check_id,
            status=status,
            progress={"done": len(selected), "total": len(selected), "current": ""},
            concurrency=workers,
            error_message="" if failed == 0 else f"{failed} 张失败",
            finished_at=finished_at,
            duration_sec=duration_sec,
        )
