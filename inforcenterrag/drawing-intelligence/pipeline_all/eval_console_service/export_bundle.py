"""链路溯源：文本区推理结果导出（解析 JSON + 规则&真值 JSON → zip）。

导出目录结构（与产品约定对齐）：
  {run_id}_text_export/
    manifest.json
    {drawing_id}/
      text_parse.json      # 对齐 214600649_dwg1 页级封装（text_areas 四块）
      text_rules_gt.json   # 文本规则定义 + 审核真值 GT-C + 本 Run 推理结论

标注导出仅预留入口（API 501），实现另开。
"""

from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_TEXT_AREA_KEYS = (
    "title_block",
    "bom",
    "revisions",
    "technical_requirements",
    "additional_block",
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe_name(s: str) -> str:
    raw = "".join(c if c.isalnum() or c in "-_." else "_" for c in (s or "").strip())
    return (raw[:120] or "drawing").strip("._") or "drawing"


def is_text_rule(rule: Dict[str, Any]) -> bool:
    return "TEXT" in str(rule.get("rule_type") or "").upper()


def is_annotation_rule(rule: Dict[str, Any]) -> bool:
    return "ANNOTATION" in str(rule.get("rule_type") or "").upper()


def build_text_parse_payload(
    drawing_id: str,
    merged: Optional[Dict[str, Any]],
    *,
    page_size: Optional[Dict[str, Any]] = None,
    created_at: str = "",
) -> Dict[str, Any]:
    """将 pipeline merged.json 包装为参考目录页级结构。"""
    src = merged if isinstance(merged, dict) else {}
    if isinstance(src.get("text_areas"), dict):
        areas = {k: list(src["text_areas"].get(k) or []) for k in _TEXT_AREA_KEYS}
        page = int(src.get("page_1based") or src.get("page") or 1)
        psz = src.get("page_size") or page_size or {}
    else:
        areas = {k: list(src.get(k) or []) for k in _TEXT_AREA_KEYS}
        page = int(src.get("page") or 1)
        psz = src.get("page_size") or page_size or {}
    out: Dict[str, Any] = {
        "drawing_id": drawing_id,
        "page_1based": page,
        "total_pages": int(src.get("total_pages") or 1),
        "created_at": created_at or str(src.get("created_at") or ""),
        "page_size": {
            "width": (psz or {}).get("width"),
            "height": (psz or {}).get("height"),
        },
        "text_areas": areas,
    }
    # 保留溯源有用的附加字段（不破坏参考结构主路径）
    if src.get("sources") is not None:
        out["sources"] = src.get("sources")
    if src.get("crop_count") is not None:
        out["crop_count"] = src.get("crop_count")
    return out


def _slim_rule(rule: Dict[str, Any]) -> Dict[str, Any]:
    """导出规则结构：保留审核契约字段；few-shot 仅保留条数摘要，避免大图塞进 zip。"""
    keep = (
        "rule_id",
        "name",
        "rule_category",
        "rule_type",
        "target_area_or_class",
        "review_area",
        "text_audit_grain",
        "property",
        "audit_prompt",
        "enabled",
        "severity",
        "version",
        "created_at",
        "updated_at",
        "deleted_at",
        "package_id",
        "drawing_formats",
        "rule_source",
        "modification_suggestion",
        "conditions",
    )
    out = {k: rule.get(k) for k in keep if k in rule}
    fs = rule.get("few_shot_examples")
    if isinstance(fs, dict):
        out["few_shot_examples"] = {
            "reference_count": len(fs.get("reference") or []),
            "positive_count": len(fs.get("positive") or []),
            "negative_count": len(fs.get("negative") or []),
        }
    return out


def _slim_prediction(result: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not isinstance(result, dict):
        return None
    return {
        "rule_id": result.get("rule_id"),
        "rule_name": result.get("rule_name"),
        "rule_type": result.get("rule_type"),
        "target": result.get("target"),
        "severity": result.get("severity"),
        "audit_status": result.get("audit_status"),
        "issue_list": result.get("issue_list") or [],
        "item_details": result.get("item_details"),
        "audit_summary": result.get("audit_summary"),
        "elapsed_sec": result.get("elapsed_sec"),
        "package_id": result.get("package_id"),
        "package_name": result.get("package_name"),
    }


def build_text_rules_gt_payload(
    *,
    drawing_id: str,
    run_id: str,
    dataset_id: str,
    text_rules: List[Dict[str, Any]],
    gt_by_rule: Dict[str, Optional[Dict[str, Any]]],
    pred_by_rule: Dict[str, Optional[Dict[str, Any]]],
) -> Dict[str, Any]:
    items: List[Dict[str, Any]] = []
    for rule in text_rules:
        rid = str(rule.get("rule_id") or "")
        if not rid:
            continue
        items.append(
            {
                "rule": _slim_rule(rule),
                "ground_truth": gt_by_rule.get(rid),
                "prediction": _slim_prediction(pred_by_rule.get(rid)),
            }
        )
    return {
        "drawing_id": drawing_id,
        "run_id": run_id,
        "dataset_id": dataset_id,
        "export_kind": "text",
        "exported_at": _utc_now(),
        "rule_count": len(items),
        "items": items,
    }


def _load_json(path: Path) -> Optional[Any]:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def _find_merged(stage_dir: Path) -> Optional[Dict[str, Any]]:
    prefer = (
        stage_dir / "text_fields" / "merged.json",
        stage_dir / "unified" / "unified_drawing.json",
        stage_dir / "unified" / "merged.json",
    )
    for p in prefer:
        data = _load_json(p)
        if isinstance(data, dict):
            return data
    tf = stage_dir / "text_fields"
    if tf.is_dir():
        for p in sorted(tf.glob("*.json")):
            data = _load_json(p)
            if isinstance(data, dict) and (
                any(k in data for k in _TEXT_AREA_KEYS) or isinstance(data.get("text_areas"), dict)
            ):
                return data
    return None


def collect_text_rules_for_run(
    *,
    run_rule_ids: List[str],
    all_rules: List[Dict[str, Any]],
    pred_results: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """本 Run 涉及的文本规则：优先 manifest rule_ids，并补上 pred 里出现的 TEXT 规则。"""
    by_id = {str(r.get("rule_id") or ""): r for r in all_rules if r.get("rule_id")}
    ordered: List[str] = []
    for rid in run_rule_ids:
        s = str(rid)
        if s and s not in ordered:
            ordered.append(s)
    for r in pred_results:
        rid = str(r.get("rule_id") or "")
        rt = str(r.get("rule_type") or "").upper()
        if rid and "TEXT" in rt and rid not in ordered:
            ordered.append(rid)
    out: List[Dict[str, Any]] = []
    for rid in ordered:
        rule = by_id.get(rid)
        if rule and is_text_rule(rule):
            out.append(rule)
            continue
        # pred 自带字段兜底（gateway 不可达时）
        for r in pred_results:
            if str(r.get("rule_id") or "") == rid and "TEXT" in str(r.get("rule_type") or "").upper():
                out.append(
                    {
                        "rule_id": rid,
                        "name": r.get("rule_name") or rid,
                        "rule_type": r.get("rule_type") or "TEXT_AREA",
                        "target_area_or_class": r.get("target"),
                        "severity": r.get("severity"),
                        "package_id": r.get("package_id"),
                        "audit_prompt": "",
                    }
                )
                break
    return out


def pack_text_export_zip(
    *,
    run_id: str,
    dataset_id: str,
    drawings: List[Dict[str, Any]],
    run_root: Path,
    read_gt_c,
    text_rules: List[Dict[str, Any]],
) -> Tuple[bytes, Dict[str, Any]]:
    """打包整 Run 文本区导出；返回 (zip_bytes, summary)。"""
    buf = io.BytesIO()
    root_name = f"{_safe_name(run_id)}_text_export"
    exported = 0
    skipped: List[Dict[str, str]] = []
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for entry in drawings:
            did = str(entry.get("drawing_id") or "")
            if not did:
                continue
            folder = f"{root_name}/{_safe_name(did)}"
            stage_dir = run_root / "drawings" / did / "stages"
            merged = _find_merged(stage_dir)
            if merged is None and not (run_root / "drawings" / did).is_dir():
                skipped.append({"drawing_id": did, "reason": "drawing_dir_missing"})
                continue
            parse_payload = build_text_parse_payload(did, merged, created_at=_utc_now())
            pred_path = run_root / "drawings" / did / "pred_report.json"
            pred = _load_json(pred_path) if pred_path.is_file() else None
            results = list((pred or {}).get("results") or []) if isinstance(pred, dict) else []
            pred_by_rule = {
                str(r.get("rule_id") or ""): r
                for r in results
                if r.get("rule_id") and "TEXT" in str(r.get("rule_type") or "").upper()
            }
            # 本图相关文本规则：全集中筛出在 pred 或有 GT 的；否则导出 Run 全部文本规则
            gt_by_rule: Dict[str, Optional[Dict[str, Any]]] = {}
            for rule in text_rules:
                rid = str(rule.get("rule_id") or "")
                gt_by_rule[rid] = read_gt_c(dataset_id, did, rid) if rid else None
            rules_payload = build_text_rules_gt_payload(
                drawing_id=did,
                run_id=run_id,
                dataset_id=dataset_id,
                text_rules=text_rules,
                gt_by_rule=gt_by_rule,
                pred_by_rule=pred_by_rule,
            )
            zf.writestr(
                f"{folder}/text_parse.json",
                json.dumps(parse_payload, ensure_ascii=False, indent=2) + "\n",
            )
            zf.writestr(
                f"{folder}/text_rules_gt.json",
                json.dumps(rules_payload, ensure_ascii=False, indent=2) + "\n",
            )
            exported += 1

        man = {
            "run_id": run_id,
            "dataset_id": dataset_id,
            "export_kind": "text",
            "exported_at": _utc_now(),
            "drawing_count": exported,
            "text_rule_count": len(text_rules),
            "text_rule_ids": [str(r.get("rule_id")) for r in text_rules],
            "files_per_drawing": ["text_parse.json", "text_rules_gt.json"],
            "skipped": skipped,
            "note": "解析结构对齐页级 text_areas；规则含定义摘要 + ground_truth + prediction。",
        }
        zf.writestr(
            f"{root_name}/manifest.json",
            json.dumps(man, ensure_ascii=False, indent=2) + "\n",
        )
    return buf.getvalue(), {
        "run_id": run_id,
        "drawing_count": exported,
        "text_rule_count": len(text_rules),
        "skipped": skipped,
    }
