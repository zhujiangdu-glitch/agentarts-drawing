"""文本轨真值辅助：table 打标 GT + 文本区存在性 → 应审计划。

打标签枚举与 ``text_extract_service`` 细标签对齐
（title_block / bom / bom_body_only / revisions / additional_block / other；
明细组互斥；历史 revisions_header_only 读时并入 revisions）。
宇宙锚点 = GT-A 的 table/note 框；不跟 pred crop_id。

应审/应跳（期望适用）与 GT-C 分母拆开：
- 期望适用：该不该送审（AUDITED/SKIP）——纯看 text_audit_grain + 块是否存在
- GT-C：送审后业务对错（PASS/FAIL/SKIP）
- area：目标块缺失仍 AUDITED；item：目标块缺失则 SKIP
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from eval_console_service.gt_instances import bbox_from_points, bbox_iou, normalize_class_id
from pipeline_shared.text_rule_applicability import text_rule_applicability_kind

TAG_TITLE = "title_block"
TAG_BOM = "bom"
# 历史别名：已废弃「明细仅表头」，normalize 时并入 bom
TAG_BOM_HEADER_ONLY = "bom_header_only"
TAG_BOM_BODY_ONLY = "bom_body_only"
TAG_REVISIONS = "revisions"
TAG_REVISIONS_HEADER_ONLY = "revisions_header_only"
TAG_ADDITIONAL = "additional_block"
TAG_OTHER = "other"
TAG_TECH = "technical_requirements"

TABLE_CONTENT_TAGS = (TAG_TITLE, TAG_BOM, TAG_REVISIONS, TAG_ADDITIONAL)

TABLE_EXTRACT_TAGS = (
    TAG_TITLE,
    TAG_REVISIONS,
    TAG_BOM,
    TAG_BOM_BODY_ONLY,
    TAG_ADDITIONAL,
)

_BOM_GROUP = (TAG_BOM, TAG_BOM_BODY_ONLY)

TABLE_TAG_OPTIONS: List[Dict[str, str]] = [
    {"value": TAG_TITLE, "label_zh": "标题栏"},
    {"value": TAG_BOM, "label_zh": "明细栏"},
    {"value": TAG_BOM_BODY_ONLY, "label_zh": "明细续列"},
    {"value": TAG_REVISIONS, "label_zh": "变更栏"},
    {"value": TAG_ADDITIONAL, "label_zh": "附加栏"},
    {"value": TAG_OTHER, "label_zh": "杂质/其它"},
]

_TAG_ALIASES = {
    "title": TAG_TITLE,
    "title_block": TAG_TITLE,
    "标题栏": TAG_TITLE,
    "bom": TAG_BOM,
    "明细栏": TAG_BOM,
    "明细表": TAG_BOM,
    # 废弃标签：明细仅表头 → 明细栏
    "bom_header_only": TAG_BOM,
    "明细仅表头": TAG_BOM,
    "仅明细表头": TAG_BOM,
    "bom_body_only": TAG_BOM_BODY_ONLY,
    "明细续列": TAG_BOM_BODY_ONLY,
    "明细仅表体": TAG_BOM_BODY_ONLY,
    "revision": TAG_REVISIONS,
    "revisions": TAG_REVISIONS,
    "变更栏": TAG_REVISIONS,
    # 废弃：变更仅表头 → 变更栏
    "revisions_header_only": TAG_REVISIONS,
    "变更栏仅表头": TAG_REVISIONS,
    "变更仅表头": TAG_REVISIONS,
    "仅变更表头": TAG_REVISIONS,
    "additional_block": TAG_ADDITIONAL,
    "additional": TAG_ADDITIONAL,
    "peripheral": TAG_ADDITIONAL,
    "附加栏": TAG_ADDITIONAL,
    "other": TAG_OTHER,
    "杂质": TAG_OTHER,
    "technical_requirements": TAG_TECH,
    "tech": TAG_TECH,
    "技术要求": TAG_TECH,
}

TEXT_AREA_KEYS = (TAG_TITLE, TAG_BOM, TAG_REVISIONS, TAG_TECH, TAG_ADDITIONAL)

DEFAULT_IOU = 0.5


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _collapse_mutex_group(tags: List[str], group: Tuple[str, ...]) -> List[str]:
    present = [t for t in group if t in tags]
    if len(present) <= 1:
        return tags
    keep = present[0]
    drop = set(group) - {keep}
    return [t for t in tags if t not in drop]


def normalize_table_tags(raw: Any) -> List[str]:
    """规范化打标 → 细标签有序去重；变更组/明细组互斥；内容与 other 互斥。"""
    candidates: List[Any] = []
    if isinstance(raw, dict):
        if isinstance(raw.get("tags"), list):
            candidates = raw["tags"]
        else:
            for k, v in raw.items():
                if v in (True, 1, "1", "true", "yes", "是"):
                    candidates.append(k)
    elif isinstance(raw, list):
        candidates = raw
    elif isinstance(raw, str):
        candidates = [x for x in raw.replace("，", ",").split(",") if x.strip()]
    ordered: List[str] = []
    for item in candidates:
        s = str(item or "").strip()
        mapped = _TAG_ALIASES.get(s.lower()) or _TAG_ALIASES.get(s) or (
            s if s in set(TABLE_EXTRACT_TAGS) | {TAG_OTHER, TAG_ADDITIONAL, TAG_TECH} else ""
        )
        if mapped and mapped not in ordered:
            ordered.append(mapped)
    ordered = _collapse_mutex_group(ordered, _BOM_GROUP)
    classic = [t for t in ordered if t in TABLE_EXTRACT_TAGS and t != TAG_ADDITIONAL]
    if classic:
        return classic
    if TAG_ADDITIONAL in ordered:
        return [TAG_ADDITIONAL]
    if TAG_TECH in ordered:
        return [TAG_TECH]
    if TAG_OTHER in ordered:
        return [TAG_OTHER]
    return [TAG_OTHER]


def coarse_tags_for_result(tags: List[str]) -> List[str]:
    """细 tags → 粗字段（title_block / bom / revisions / additional_block）。"""
    out: List[str] = []
    for t in tags or []:
        if t == TAG_TITLE and TAG_TITLE not in out:
            out.append(TAG_TITLE)
        elif t in (TAG_BOM, TAG_BOM_HEADER_ONLY, TAG_BOM_BODY_ONLY) and TAG_BOM not in out:
            out.append(TAG_BOM)
        elif t in (TAG_REVISIONS, TAG_REVISIONS_HEADER_ONLY) and TAG_REVISIONS not in out:
            out.append(TAG_REVISIONS)
        elif t == TAG_ADDITIONAL and TAG_ADDITIONAL not in out:
            out.append(TAG_ADDITIONAL)
    return out


def _layout_region_type(label: str) -> str:
    s = str(label or "").strip().lower()
    if s in ("table", "表格"):
        return "table"
    if s in ("note", "注记", "技术要求"):
        return "note"
    return ""


def iter_gt_a_text_crops(gt_a: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """GT-A LabelMe → table/note 宇宙行（稳定 gt_crop_id）。"""
    if not isinstance(gt_a, dict):
        return []
    out: List[Dict[str, Any]] = []
    for i, s in enumerate(gt_a.get("shapes") or []):
        if not isinstance(s, dict):
            continue
        rt = _layout_region_type(str(s.get("label") or ""))
        if not rt:
            continue
        bb = bbox_from_points(s.get("points"))
        if not bb:
            continue
        out.append(
            {
                "gt_crop_id": f"gta_{i:04d}",
                "region_type": rt,
                "class_zh": "表格" if rt == "table" else "注记",
                "bbox": bb,
                "fixed_tag": rt == "note",
            }
        )
    return out


def _match_pred_tag(
    bbox: Any,
    pred_rows: Sequence[Dict[str, Any]],
    *,
    iou_thresh: float = DEFAULT_IOU,
) -> Optional[Dict[str, Any]]:
    """IoU 最高且 ≥ 阈值的单个 pred（兼容旧逻辑）。"""
    best = None
    best_iou = iou_thresh
    for p in pred_rows or []:
        if not isinstance(p, dict):
            continue
        iou = bbox_iou(bbox, p.get("bbox"))
        if iou >= best_iou:
            best_iou = iou
            best = p
    return best


def _prefill_tags_from_pred(
    bbox: Any,
    pred_rows: Sequence[Dict[str, Any]],
    *,
    iou_thresh: float = DEFAULT_IOU,
) -> List[str]:
    """GT-A 框 ← pred 打标反哺。

    策略：所有 IoU≥阈值的 pred 框的 tags **并集**（再走互斥规范化）。
    覆盖：推理把一块拆成多块、或一块 GT 覆盖多个 pred 切图时，预填尽量不丢标签。
    若均无重叠 → 空列表（需人工勾选）。
    """
    hits: List[Tuple[float, Dict[str, Any]]] = []
    for p in pred_rows or []:
        if not isinstance(p, dict):
            continue
        iou = bbox_iou(bbox, p.get("bbox"))
        if iou >= iou_thresh:
            hits.append((iou, p))
    if not hits:
        return []
    hits.sort(key=lambda x: x[0], reverse=True)
    merged: List[str] = []
    for _, p in hits:
        for t in normalize_table_tags(p.get("tags")):
            if t not in merged:
                merged.append(t)
    return normalize_table_tags(merged)


def build_table_tag_editor_rows(
    gt_a: Optional[Dict[str, Any]],
    *,
    saved_doc: Optional[Dict[str, Any]] = None,
    pred_tag_rows: Optional[Sequence[Dict[str, Any]]] = None,
    target_size: Optional[Tuple[float, float]] = None,
) -> List[Dict[str, Any]]:
    """打标编辑行：宇宙=GT-A table/note；预填=pred；已存=table_tags.json。"""
    crops = iter_gt_a_text_crops(gt_a)
    src = (
        float((gt_a or {}).get("imageWidth") or 0),
        float((gt_a or {}).get("imageHeight") or 0),
    )
    dst = target_size or src

    saved_by_id: Dict[str, List[str]] = {}
    if isinstance(saved_doc, dict):
        for c in saved_doc.get("crops") or []:
            if isinstance(c, dict) and c.get("gt_crop_id"):
                saved_by_id[str(c["gt_crop_id"])] = normalize_table_tags(c.get("tags"))

    rows: List[Dict[str, Any]] = []
    for c in crops:
        bb = list(c["bbox"])
        if src[0] > 0 and dst and dst[0] > 0 and (src[0] != dst[0] or src[1] != dst[1]):
            sx, sy = dst[0] / src[0], dst[1] / src[1]
            bb = [bb[0] * sx, bb[1] * sy, bb[2] * sx, bb[3] * sy]

        gid = c["gt_crop_id"]
        if c["fixed_tag"]:
            tags = [TAG_TECH]
            prefill: List[str] = [TAG_TECH]
        else:
            tags = list(saved_by_id.get(gid) or [])
            prefill = _prefill_tags_from_pred(bb, pred_tag_rows or [])
            if not tags and prefill:
                tags = list(prefill)

        rows.append(
            {
                "id": gid,
                "gt_crop_id": gid,
                "label": gid,
                "region_type": c["region_type"],
                "class_zh": c["class_zh"],
                "bbox": bb,
                "tags": tags,
                "tags_text": "+".join(tags) if tags else "—",
                "prefill_tags": prefill,
                "fixed_tag": bool(c["fixed_tag"]),
                "kind": "table_tag",
                "needs_tag": not bool(c["fixed_tag"]),
            }
        )
    return rows


def apply_table_tag_items(
    gt_a: Dict[str, Any],
    items: Sequence[Dict[str, Any]],
    *,
    drawing_id: str = "",
    reviewer: str = "eval-expert",
    notes: str = "",
    source_run_id: str = "",
) -> Dict[str, Any]:
    """按人工录入生成 table_tags.json（仅覆盖提交的 gt_crop_id）。"""
    universe = {c["gt_crop_id"]: c for c in iter_gt_a_text_crops(gt_a)}
    patch: Dict[str, List[str]] = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        gid = str(it.get("gt_crop_id") or it.get("id") or "").strip()
        if not gid or gid not in universe:
            continue
        if universe[gid]["fixed_tag"]:
            patch[gid] = [TAG_TECH]
        else:
            patch[gid] = normalize_table_tags(it.get("tags"))

    crops_out: List[Dict[str, Any]] = []
    for gid, base in universe.items():
        tags = patch.get(gid) or ([TAG_TECH] if base["fixed_tag"] else [])
        if not tags and not base["fixed_tag"]:
            continue
        crops_out.append(
            {
                "gt_crop_id": gid,
                "region_type": base["region_type"],
                "bbox": base["bbox"],
                "tags": tags if not base["fixed_tag"] else [TAG_TECH],
                "fixed_tag": bool(base["fixed_tag"]),
            }
        )

    return {
        "drawing_id": drawing_id,
        "source": "gt_table_tags_editor",
        "crops": crops_out,
        "_meta": {
            "reviewer": reviewer,
            "reviewed_at": _utc_now(),
            "notes": notes,
            "source_run_id": source_run_id,
            "filled_n": len([c for c in crops_out if c.get("tags")]),
            "universe_n": len(universe),
        },
    }


def remap_table_tags_to_new_layout(
    old_tags: Optional[Dict[str, Any]],
    new_gt_a: Dict[str, Any],
    *,
    drawing_id: str = "",
    iou_thresh: float = DEFAULT_IOU,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """替换 GT-A 后，按框 IoU 把旧 table_tags 迁到新宇宙（gta_xxxx 会随 shapes 下标变化）。"""
    universe = iter_gt_a_text_crops(new_gt_a)
    old_crops: List[Dict[str, Any]] = []
    if isinstance(old_tags, dict):
        for c in old_tags.get("crops") or []:
            if isinstance(c, dict) and c.get("gt_crop_id"):
                old_crops.append(c)

    pairs: List[Tuple[float, int, int]] = []
    for oi, oc in enumerate(old_crops):
        for ni, nc in enumerate(universe):
            iou = bbox_iou(oc.get("bbox"), nc.get("bbox"))
            if iou >= iou_thresh:
                pairs.append((iou, oi, ni))
    pairs.sort(key=lambda x: x[0], reverse=True)

    used_o: set = set()
    used_n: set = set()
    new_id_to_old: Dict[str, Dict[str, Any]] = {}
    for _iou, oi, ni in pairs:
        if oi in used_o or ni in used_n:
            continue
        used_o.add(oi)
        used_n.add(ni)
        new_id_to_old[universe[ni]["gt_crop_id"]] = old_crops[oi]

    items: List[Dict[str, Any]] = []
    remapped = 0
    for nc in universe:
        old = new_id_to_old.get(nc["gt_crop_id"])
        if not old:
            continue
        remapped += 1
        items.append({"gt_crop_id": nc["gt_crop_id"], "tags": list(old.get("tags") or [])})

    doc = apply_table_tag_items(
        new_gt_a,
        items,
        drawing_id=drawing_id,
        notes="remapped after GT-A replace",
    )
    stats = {
        "universe_n": len(universe),
        "old_n": len(old_crops),
        "remapped_n": remapped,
        "dropped_n": max(0, len(old_crops) - remapped),
        "unmatched_new_n": max(0, len(universe) - remapped),
    }
    return doc, stats


def areas_present_from_table_tags(doc: Optional[Dict[str, Any]]) -> set:
    """打标 GT → 图上应存在的语义块集合。"""
    present: set = set()
    if not isinstance(doc, dict):
        return present
    for c in doc.get("crops") or []:
        if not isinstance(c, dict):
            continue
        if c.get("fixed_tag") or str(c.get("region_type") or "") == "note":
            present.add(TAG_TECH)
            continue
        for t in coarse_tags_for_result(normalize_table_tags(c.get("tags"))):
            present.add(t)
    return present


def _gt_e_area_is_present(val: Any) -> bool:
    """块是否「存在」：显式 _explicit_empty 视为不存在。"""
    if isinstance(val, str) and val.strip():
        return True
    if not isinstance(val, list) or not val:
        return False
    for r in val:
        if isinstance(r, dict) and r.get("_explicit_empty"):
            return False
    return True


def areas_present_from_gt_e(gt_e: Optional[Any]) -> set:
    """GT-E 非空列表 → 语义块存在（_explicit_empty 不算存在）。"""
    present: set = set()
    if not isinstance(gt_e, dict):
        return present
    areas = gt_e.get("text_areas") if isinstance(gt_e.get("text_areas"), dict) else gt_e
    if not isinstance(areas, dict):
        return present
    for key in TEXT_AREA_KEYS:
        val = areas.get(key)
        if _gt_e_area_is_present(val):
            present.add(key)
    return present


def _rule_is_text(rule: Dict[str, Any]) -> bool:
    rt = str(rule.get("rule_type") or "").upper()
    return "TEXT" in rt


def areas_present_from_pred_text_areas(text_areas: Optional[Any]) -> set:
    """推理四块非空 → 语义块存在（与 GT-E 判定口径一致）。"""
    return areas_present_from_gt_e(text_areas)


def build_text_area_presence_align(
    *,
    table_tags_doc: Optional[Dict[str, Any]] = None,
    gt_e: Optional[Any] = None,
    pred_text_areas: Optional[Any] = None,
) -> Dict[str, Any]:
    """文本轨「块存在性」对齐：真值有哪些语义块 vs 推理抽到了哪些。

    - 漏提 FN：真值认定存在、推理四块为空
    - 多提 FP：推理有内容、真值未认定该块
    与标注检测框 IoU 对齐不同，这里按语义块（标题栏/明细/变更/技术要求）对照。
    """
    gt_set = areas_present_from_table_tags(table_tags_doc) | areas_present_from_gt_e(gt_e)
    pred_set = areas_present_from_pred_text_areas(pred_text_areas)
    tp = sorted(gt_set & pred_set)
    fn = sorted(gt_set - pred_set)
    fp = sorted(pred_set - gt_set)
    denom = len(tp) + len(fn)
    return {
        "gt_areas": sorted(gt_set),
        "pred_areas": sorted(pred_set),
        "tp": tp,
        "fn": fn,
        "fp": fp,
        "summary": {
            "tp": len(tp),
            "fn": len(fn),
            "fp": len(fp),
            "coverage": round(len(tp) / denom, 4) if denom else None,
        },
    }


def build_expected_text_audit_plan(
    *,
    rules: Sequence[Dict[str, Any]],
    table_tags_doc: Optional[Dict[str, Any]] = None,
    gt_e: Optional[Any] = None,
    drawing_id: str = "",
) -> Dict[str, Any]:
    """文本规则应审/应跳过（期望适用）——纯 grain 代码逻辑。

    块存在宇宙 = GT-T 打标 ∪ GT-E 非空（不以 pred 为宇宙）。
    - text_audit_grain=area：无论目标块是否在宇宙中 → AUDITED（空块也要送审）
    - text_audit_grain=item：目标块在宇宙中 → AUDITED，否则 SKIP
    """
    present = areas_present_from_table_tags(table_tags_doc) | areas_present_from_gt_e(gt_e)
    per_rule: List[Dict[str, Any]] = []
    for rule in rules:
        if not isinstance(rule, dict) or not _rule_is_text(rule):
            continue
        rid = str(rule.get("rule_id") or rule.get("id") or "")
        if not rid:
            continue
        target = normalize_text_area_target(
            rule.get("target_area_or_class") or rule.get("target") or ""
        )
        hit = bool(target and target in present)
        kind = text_rule_applicability_kind(rule)
        grain = "item" if kind == "field" else "area"
        if grain == "area":
            expected = "AUDITED"
            reason = "area_grain_always_audit"
        else:
            expected = "AUDITED" if hit else "SKIP"
            reason = "area_present" if hit else "item_grain_empty_skip"
        per_rule.append(
            {
                "rule_id": rid,
                "rule_name": rule.get("name") or rule.get("rule_name") or rid,
                "target": target,
                "applicability": "text_audit_grain",
                "applicability_kind": kind,
                "text_audit_grain": grain,
                "expected_status": expected,
                "area_present": hit,
                "expected_reason": reason,
            }
        )
    audited_n = sum(1 for r in per_rule if r["expected_status"] == "AUDITED")
    skip_n = sum(1 for r in per_rule if r["expected_status"] == "SKIP")
    return {
        "drawing_id": drawing_id,
        "areas_present": sorted(present),
        "rules_n": len(per_rule),
        "expected_audited_n": audited_n,
        "expected_skip_rules_n": skip_n,
        "per_rule": per_rule,
        "source": {
            "table_tags": bool(table_tags_doc),
            "gt_e": bool(gt_e),
        },
    }


def normalize_text_area_target(raw: Any) -> str:
    """规则 target → 四块标准键。"""
    target = normalize_class_id(str(raw or ""))
    aliases = {
        "title": TAG_TITLE,
        "tech": TAG_TECH,
        "technical": TAG_TECH,
        "明细": TAG_BOM,
        "明细栏": TAG_BOM,
        "标题栏": TAG_TITLE,
        "变更栏": TAG_REVISIONS,
        "技术要求": TAG_TECH,
    }
    return aliases.get(target, target)


def _pick_text_areas_obj(obj: Any) -> Dict[str, Any]:
    if not isinstance(obj, dict):
        return {}
    if isinstance(obj.get("text_areas"), dict):
        return obj["text_areas"]
    return {k: obj[k] for k in TEXT_AREA_KEYS if k in obj}


def extract_area_field_summaries(text_areas_or_gt_e: Any, target: str, *, limit: int = 8) -> List[Dict[str, Any]]:
    """从 GT-E 或 pred 四块抽出单块字段摘要（供溯源卡对照）。"""
    areas = _pick_text_areas_obj(text_areas_or_gt_e)
    tgt = normalize_text_area_target(target)
    rows = areas.get(tgt)
    if not isinstance(rows, list):
        return []
    out: List[Dict[str, Any]] = []
    for item in rows[:limit]:
        if isinstance(item, str):
            text = item.strip()
            if text:
                out.append({"kind": "text", "text": text[:120]})
            continue
        if not isinstance(item, dict):
            continue
        if tgt == TAG_TECH or "text" in item:
            text = str(item.get("text") or "").strip()
            if text:
                out.append({"kind": "text", "text": text[:120]})
            continue
        if "label" in item or "value" in item:
            out.append(
                {
                    "kind": "kv",
                    "label": str(item.get("label") or "")[:80],
                    "value": None if item.get("value") is None else str(item.get("value"))[:80],
                }
            )
            continue
        # bom/revisions 行：取前几个非空业务列
        cells = []
        for k, v in item.items():
            if str(k).startswith("_") or k in (
                "ocr_line_indices",
                "box_page_norm",
                "box_page",
                "box_crop",
                "box",
                "is_inferred",
            ):
                continue
            if v is None or str(v).strip() == "":
                continue
            cells.append(f"{k}={v}")
            if len(cells) >= 4:
                break
        if cells:
            out.append({"kind": "row", "text": " · ".join(cells)[:160]})
    return out


def _pred_result_is_audited(st: str) -> bool:
    u = str(st or "").upper()
    return u in {"PASS", "FAIL"}


def _pred_status_from_result(r: Dict[str, Any]) -> str:
    st = str(r.get("audit_status") or r.get("pred") or "").upper()
    summary = str(r.get("audit_summary") or r.get("summary") or "")
    if st == "PASS" and (
        "跳过审核" in summary or "无该类别" in summary or ("无数据行" in summary and "跳过" in summary)
    ):
        return "SKIP"
    return st or "—"


def _blame_for_applicability(
    *,
    expected: str,
    pred_audited: bool,
    target: str,
    text_area_align: Optional[Dict[str, Any]],
) -> Tuple[str, str]:
    """适用性不一致 → (blame_node, blame_zh)。"""
    align = text_area_align or {}
    fn = set(align.get("fn") or [])
    fp = set(align.get("fp") or [])
    gt_areas = set(align.get("gt_areas") or [])
    pred_areas = set(align.get("pred_areas") or [])
    tgt = normalize_text_area_target(target)

    if expected == "AUDITED" and not pred_audited:
        # 少送审：真值认为该审，推理跳过
        if tgt in fn or (tgt in gt_areas and tgt not in pred_areas):
            return "text_fields", "OCR/VLM推导（真值有该块，推理四块为空/漏提）"
        if tgt in pred_areas:
            return "audit", "模型审核（上游已抽出该块，但仍判定跳过）"
        return "table_tags", "table分类打标/版面（真值认定有块，但推理链路未形成可审块）"

    if expected == "SKIP" and pred_audited:
        # 多送审：真值认为该跳，推理却审了
        if tgt in fp or (tgt in pred_areas and tgt not in gt_areas):
            return "text_fields", "OCR/VLM推导（推理多提了该块，或打标未认定存在）"
        return "audit", "模型审核（真值应跳过，但规则仍被送审）"

    return "unknown", "待确认"


def build_text_audit_completeness(
    *,
    expected_text: Dict[str, Any],
    pred_results: Sequence[Dict[str, Any]],
    text_area_align: Optional[Dict[str, Any]] = None,
    gt_e: Optional[Any] = None,
    pred_text_areas: Optional[Any] = None,
    gt_c_by_rule: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """文本规则：期望应审集合 vs 实际送审集合 + 粗归因。

    - over_audit：期望 SKIP，pred 为 PASS/FAIL（多送审）
    - under_audit：期望 AUDITED，pred 为 SKIP/空（少送审）
    - content_mismatch：双方均送审且已有 GT-C，结论与期望不一致（对照 GT-E）
    """
    exp_rows = {
        str(r.get("rule_id")): r
        for r in (expected_text or {}).get("per_rule") or []
        if isinstance(r, dict) and r.get("rule_id")
    }
    pred_by_id: Dict[str, Dict[str, Any]] = {}
    for r0 in pred_results or []:
        if not isinstance(r0, dict):
            continue
        if not _rule_is_text(r0) and "TEXT" not in str(r0.get("rule_type") or "").upper():
            # pred 结果可能缺 rule_type；若 id 在 expected 文本计划里也纳入
            rid0 = str(r0.get("rule_id") or "")
            if rid0 not in exp_rows:
                continue
        rid = str(r0.get("rule_id") or "")
        if rid:
            pred_by_id[rid] = r0

    gt_c_by_rule = gt_c_by_rule or {}
    over_audit: List[Dict[str, Any]] = []
    under_audit: List[Dict[str, Any]] = []
    content_mismatch: List[Dict[str, Any]] = []
    per_rule: List[Dict[str, Any]] = []

    all_ids = sorted(set(exp_rows) | set(pred_by_id))
    for rid in all_ids:
        exp = exp_rows.get(rid) or {}
        pred = pred_by_id.get(rid) or {}
        target = normalize_text_area_target(
            exp.get("target") or pred.get("target") or pred.get("target_area_or_class") or ""
        )
        expected_status = str(exp.get("expected_status") or ("AUDITED" if rid in exp_rows else "—"))
        pred_status = _pred_status_from_result(pred) if pred else "—"
        pred_audited = _pred_result_is_audited(pred_status)
        expected_audited = expected_status == "AUDITED"

        applicability = "ok"
        blame_node, blame_zh = "—", ""
        if expected_audited and not pred_audited:
            applicability = "under_audit"
            blame_node, blame_zh = _blame_for_applicability(
                expected="AUDITED",
                pred_audited=False,
                target=target,
                text_area_align=text_area_align,
            )
        elif (not expected_audited and expected_status == "SKIP") and pred_audited:
            applicability = "over_audit"
            blame_node, blame_zh = _blame_for_applicability(
                expected="SKIP",
                pred_audited=True,
                target=target,
                text_area_align=text_area_align,
            )

        gt_fields = extract_area_field_summaries(gt_e, target)
        pred_fields = extract_area_field_summaries(pred_text_areas, target)

        gt_c = gt_c_by_rule.get(rid) if isinstance(gt_c_by_rule.get(rid), dict) else None
        gtc_exp = str((gt_c or {}).get("expected_status") or "").upper() if gt_c else ""
        content_kind = "none"
        content_attr = ""
        if pred_audited and gtc_exp in {"PASS", "FAIL"} and gtc_exp != pred_status:
            content_kind = "content"
            content_attr = "OCR/VLM推导（字段内容与 GT-E / 审核期望不一致）"
        elif pred_audited and expected_audited and gtc_exp == "SKIP":
            # 少见：块存在应审，但业务真值标 SKIP
            content_kind = "applicability"
            content_attr = "审核真值期望跳过"

        row = {
            "rule_id": rid,
            "rule_name": exp.get("rule_name") or pred.get("rule_name") or pred.get("name") or rid,
            "target": target,
            "expected_status": expected_status,
            "pred_status": pred_status,
            "applicability": applicability,
            "applicability_kind": exp.get("applicability_kind") or "",
            "blame_node": blame_node if applicability != "ok" else "",
            "blame_zh": blame_zh,
            "mismatch_kind": (
                "applicability"
                if applicability != "ok"
                else (content_kind if content_kind != "none" else "none")
            ),
            "attribution": blame_zh or content_attr,
            "gt_fields": gt_fields,
            "pred_fields": pred_fields,
            "gtc_expected": gtc_exp or None,
            "area_present_gt": bool(exp.get("area_present")),
        }
        per_rule.append(row)
        if applicability == "over_audit":
            over_audit.append(row)
        elif applicability == "under_audit":
            under_audit.append(row)
        if content_kind == "content":
            content_mismatch.append(row)

    expected_audited_ids = sorted(
        rid for rid, r in exp_rows.items() if r.get("expected_status") == "AUDITED"
    )
    actual_audited_ids = sorted(
        rid for rid, r in pred_by_id.items() if _pred_result_is_audited(_pred_status_from_result(r))
    )
    return {
        "expected_audited_rule_ids": expected_audited_ids,
        "actual_audited_rule_ids": actual_audited_ids,
        "expected_audited_n": len(expected_audited_ids),
        "actual_audited_n": len(actual_audited_ids),
        "over_audit_n": len(over_audit),
        "under_audit_n": len(under_audit),
        "content_mismatch_n": len(content_mismatch),
        "over_audit": over_audit,
        "under_audit": under_audit,
        "content_mismatch": content_mismatch,
        "per_rule": per_rule,
    }


def normalize_gt_e_payload(payload: Any, *, drawing_id: str = "") -> Dict[str, Any]:
    """接纳/保存 GT-E：统一为文本区列表结构（含附加栏）。"""
    if isinstance(payload, dict) and isinstance(payload.get("text_areas"), dict):
        areas = dict(payload["text_areas"])
        meta = {k: v for k, v in payload.items() if k != "text_areas"}
    elif isinstance(payload, dict):
        areas = {k: payload.get(k) for k in TEXT_AREA_KEYS if k in payload}
        meta = {k: v for k, v in payload.items() if k not in TEXT_AREA_KEYS and k != "_meta"}
    else:
        areas = {}
        meta = {}

    def _as_list(v: Any) -> List[Any]:
        if v is None:
            return []
        if isinstance(v, list):
            return v
        if isinstance(v, str) and v.strip():
            return [{"text": v.strip()}]
        return []

    out = {
        "drawing_id": drawing_id or meta.get("drawing_id") or "",
        "title_block": _as_list(areas.get(TAG_TITLE)),
        "additional_block": _as_list(areas.get(TAG_ADDITIONAL)),
        "bom": _as_list(areas.get(TAG_BOM)),
        "revisions": _as_list(areas.get(TAG_REVISIONS)),
        "technical_requirements": _as_list(areas.get(TAG_TECH)),
    }
    if meta.get("notes") is not None:
        out["notes"] = meta.get("notes")
    return out


# ---------------------------------------------------------------------------
# GT-T / GT-E 字段级 Precision / Recall / F1（录入页实时对照用）
# ---------------------------------------------------------------------------


def _prf(tp: int, fp: int, fn: int) -> Dict[str, Any]:
    precision = (tp / (tp + fp)) if (tp + fp) else None
    recall = (tp / (tp + fn)) if (tp + fn) else None
    if precision is None or recall is None:
        f1 = None
    elif precision + recall == 0:
        f1 = 0.0
    else:
        f1 = 2 * precision * recall / (precision + recall)
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "gt_n": tp + fn,
        "pred_n": tp + fp,
    }


def _norm_field_text(v: Any) -> str:
    if v is None:
        return ""
    return " ".join(str(v).strip().split())


def _field_match_key(v: Any) -> str:
    """标题栏/附加栏键值比对键。

    - 纯中文：忽略空白（「重 量」≡「重量」；「第 张」≡「第张」）
    - 全半角括号/冒号统一（「借（通）」≡「借(通)」；比例「1：1」≡「1:1」）
    - 冒号两侧空白去掉（「1 : 1」≡「1:1」）
    - 不剥单位、不做「单重↔单件重量」等同义映射（明细列名仍靠抽取准确性）
    """
    s = _norm_field_text(v)
    if not s:
        return ""
    for a, b in (
        ("（", "("),
        ("）", ")"),
        ("【", "["),
        ("】", "]"),
        ("：", ":"),
    ):
        s = s.replace(a, b)
    s = re.sub(r"\s*:\s*", ":", s)
    compact = re.sub(r"\s+", "", s)
    if compact and re.fullmatch(r"[\u4e00-\u9fff]+", compact):
        return compact
    # 中文 + 括号（附加栏登记类字段）也压空白，便于全半角统一后对齐
    if compact and re.fullmatch(r"[\u4e00-\u9fff()\[\]]+", compact):
        return compact
    return s


_GT_E_ROW_SKIP_KEYS = frozenset(
    {
        "ocr_line_indices",
        "box_page_norm",
        "box_page",
        "box_crop",
        "box",
        "is_inferred",
        "_source_crop",
        "_header_only",
        "_explicit_empty",
        "_headers",
        "confidence",
        "score",
        "label_line_indices",
        "value_line_indices",
    }
)


_TAG_LABEL_ZH = {o["value"]: o["label_zh"] for o in TABLE_TAG_OPTIONS}
_TAG_LABEL_ZH[TAG_TECH] = "技术要求"


def _tags_zh(tags: Sequence[str]) -> str:
    return ",".join(_TAG_LABEL_ZH.get(t, t) for t in tags) if tags else "—"


def score_table_tags_from_editor_rows(
    rows: Sequence[Dict[str, Any]],
    *,
    gt_source: str = "effective",
) -> Dict[str, Any]:
    """GT-T：以 **table/note 实例（GT-A 框）** 为计算单元（评价的是推理，不是真值）。

    - 正确：细标签集合完全一致
    - 推理漏标：真值粗类（标题栏/明细/变更）在推理中完全缺失
      （``bom``↔``bom_body_only`` 等同粗类细标替换 **不算漏标**）
    - 推理错标：细标签不一致，但推理仍覆盖了对应粗类，或推理多标了粗类
    - 完全没选对：未全对，且与真值细标签交集为空（含推理为空）
    - 少选或多选：未全对，但与真值细标签仍有交集（部分对、有漏或有多）
    """
    exact_n = 0
    miss_n = 0
    wrong_n = 0
    none_correct_n = 0
    partial_n = 0
    scored = 0
    over: List[str] = []
    under: List[str] = []
    wrong: List[str] = []
    per_instance: List[Dict[str, Any]] = []

    for r in rows or []:
        if not isinstance(r, dict):
            continue
        gid = str(r.get("gt_crop_id") or r.get("id") or "")
        rt = str(r.get("region_type") or r.get("class_zh") or "")
        if r.get("fixed_tag") or r.get("needs_tag") is False:
            gt = set(normalize_table_tags(r.get("tags") or [TAG_TECH]))
            pred = set(normalize_table_tags(r.get("prefill_tags") or [TAG_TECH]))
            if not pred:
                pred = set(gt)
        else:
            gt = set(normalize_table_tags(r.get("tags")))
            pred = set(normalize_table_tags(r.get("prefill_tags")))
        if not gt and not pred:
            continue
        scored += 1

        gt_coarse = set(coarse_tags_for_result(list(gt)))
        pred_coarse = set(coarse_tags_for_result(list(pred)))
        # note 固定 tech：粗类空，用细标签本身比较
        if TAG_TECH in gt or TAG_TECH in pred:
            gt_coarse = gt_coarse | ({TAG_TECH} if TAG_TECH in gt else set())
            pred_coarse = pred_coarse | ({TAG_TECH} if TAG_TECH in pred else set())

        is_exact = gt == pred
        # 漏标：粗类在真值有、推理完全没有（细标替换同粗类不算）
        missed_coarse = gt_coarse - pred_coarse
        is_miss = bool(missed_coarse)
        # 错标：未全对，且（多了粗类，或同粗类细标不一致）
        is_wrong = (not is_exact) and bool(pred) and (
            bool(pred_coarse - gt_coarse) or bool(gt_coarse & pred_coarse)
        )
        # 推理为空而真值非空 → 只算漏标
        if not pred and gt:
            is_miss = True
            is_wrong = False

        # 干净二分（互斥）：未全对 → 完全没选对 / 少选或多选
        is_none_correct = False
        is_partial = False
        if not is_exact:
            if not (gt & pred):
                is_none_correct = True
            else:
                is_partial = True

        if is_exact:
            exact_n += 1
        if is_miss:
            miss_n += 1
            under.append(
                f"{gid}（{rt or 'table'}）推理漏标粗类: {_tags_zh(sorted(missed_coarse))}"
                if gid
                else f"推理漏标粗类: {_tags_zh(sorted(missed_coarse))}"
            )
        if is_wrong:
            wrong_n += 1
            over.append(
                f"{gid}（{rt or 'table'}）推理错标: {_tags_zh(sorted(pred))}（真值 {_tags_zh(sorted(gt))}）"
                if gid
                else f"推理错标: {_tags_zh(sorted(pred))}（真值 {_tags_zh(sorted(gt))}）"
            )
        if is_none_correct:
            none_correct_n += 1
        if is_partial:
            partial_n += 1
        if is_miss or is_wrong:
            wrong.append(
                f"{gid}: 推理[{_tags_zh(sorted(pred))}] ↔ 真值[{_tags_zh(sorted(gt))}]"
            )
        per_instance.append(
            {
                "gt_crop_id": gid,
                "region_type": rt,
                "exact": is_exact,
                "miss": is_miss,
                "wrong": is_wrong,
                "none_correct": is_none_correct,
                "partial": is_partial,
                "gt_tags": sorted(gt),
                "pred_tags": sorted(pred),
                "missed_coarse": sorted(missed_coarse),
            }
        )

    acc = (exact_n / scored) if scored else None
    miss_rate = (miss_n / scored) if scored else None
    wrong_rate = (wrong_n / scored) if scored else None
    none_correct_rate = (none_correct_n / scored) if scored else None
    partial_rate = (partial_n / scored) if scored else None
    block = _prf(exact_n, wrong_n, miss_n)
    block.update(
        {
            "unit": "instance",
            "scored_crop_n": scored,
            "exact_crop_n": exact_n,
            "miss_crop_n": miss_n,
            "wrong_crop_n": wrong_n,
            "none_correct_n": none_correct_n,
            "partial_n": partial_n,
            "exact_crop_rate": acc,
            "miss_rate": miss_rate,
            "wrong_rate": wrong_rate,
            "none_correct_rate": none_correct_rate,
            "partial_rate": partial_rate,
            "instance_accuracy": acc,
            "gt_source": gt_source,
            "over_detected": over,
            "under_detected": under,
            "wrong_detected": wrong,
            "per_instance": per_instance,
            "note": (
                "评价推理：漏标=粗类未覆盖；同粗类细标替换（如明细栏↔续列）只计错标；"
                "完全没选对/少选或多选为未全对的互斥二分（按细标签交集）"
            ),
        }
    )
    return block


def _title_block_tokens(rows: Any) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    if not isinstance(rows, list):
        return out
    for r in rows:
        if not isinstance(r, dict):
            continue
        label = _norm_field_text(r.get("label"))
        value = _norm_field_text(r.get("value"))
        if not label and not value:
            continue
        out.append((label, value))
    return out


def _table_row_token(row: Dict[str, Any]) -> Tuple[Tuple[str, str], ...]:
    """正文行 token：保留列出现顺序（不按列名排序），供按位比值。"""
    cells: List[Tuple[str, str]] = []
    for k, v in row.items():
        sk = str(k)
        if sk.startswith("_") or sk in _GT_E_ROW_SKIP_KEYS or sk.endswith("_box_page_norm") or sk.endswith(
            "_ocr_line_indices"
        ):
            continue
        # 空单元格不进 token：避免「真值材料=空 / 推理缺材料列」因列数不同被打成错检
        nv = _norm_field_text(v)
        if not nv or nv.lower() in {
            "-",
            "—",
            "－",
            "/",
            "无",
            "n/a",
            "na",
            "null",
            "none",
        }:
            continue
        cells.append((sk, nv))
    return tuple(cells)


def _table_row_header_keys(row: Dict[str, Any]) -> List[str]:
    """一行全部业务列名（含空值列；保留出现顺序）。"""
    keys: List[str] = []
    for k in row.keys():
        sk = str(k)
        if sk.startswith("_") or sk in _GT_E_ROW_SKIP_KEYS or sk.endswith("_box_page_norm") or sk.endswith(
            "_ocr_line_indices"
        ):
            continue
        keys.append(sk)
    return keys


def _norm_table_cell_match_key(s: Any) -> str:
    """明细/变更单元格比对键：去空白、统一乘号、纯中文忽略字间空格。"""
    t = _norm_field_text(s)
    if not t:
        return ""
    for a, b in (
        ("×", "x"),
        ("✕", "x"),
        ("✖", "x"),
        ("＊", "x"),
        ("*", "x"),
        ("ｘ", "x"),
        ("Ｘ", "x"),
        ("Ø", "φ"),
        ("ø", "φ"),
        ("Φ", "φ"),
    ):
        t = t.replace(a, b)
    t = t.lower()
    compact = re.sub(r"\s+", "", t)
    if compact and re.fullmatch(r"[\u4e00-\u9fff]+", compact):
        return compact
    return compact if re.search(r"[\u4e00-\u9fff]", compact) else t


def _soft_table_header(k: Any) -> str:
    return _field_match_key(k) or str(k or "").strip()


def _table_row_as_soft_dict(tok: Tuple[Tuple[str, str], ...]) -> Dict[str, str]:
    """兼容旧逻辑：按软表头聚合成 dict（仅调试/展示用；正文比对已改为按列序）。"""
    out: Dict[str, str] = {}
    for k, v in tok:
        sk = _soft_table_header(k)
        out[sk] = _norm_table_cell_match_key(v)
    return out


def _table_row_values(tok: Tuple[Tuple[str, str], ...]) -> List[str]:
    return [_norm_table_cell_match_key(v) for _, v in tok]


def _table_tokens_equal(
    a: Tuple[Tuple[str, str], ...],
    b: Tuple[Tuple[str, str], ...],
) -> bool:
    """正文行相等：只按列序比值，列名字符串不参与（表头另有 header 指标）。"""
    va = _table_row_values(a)
    vb = _table_row_values(b)
    if len(va) != len(vb):
        return False
    return all(x == y for x, y in zip(va, vb))


def _bom_rev_tokens(rows: Any) -> List[Tuple[Tuple[str, str], ...]]:
    out: List[Tuple[Tuple[str, str], ...]] = []
    if not isinstance(rows, list):
        return out
    for r in rows:
        if not isinstance(r, dict):
            continue
        # 仅表头占位不算内容单元（不参与多检/漏检/错检）
        if r.get("_header_only"):
            continue
        if r.get("_explicit_empty"):
            continue
        tok = _table_row_token(r)
        if tok:
            out.append(tok)
    return out


def _bom_header_names(rows: Any) -> List[str]:
    """明细栏表头列名：取业务列最多的一行的全部列 key（含空值列）。"""
    if not isinstance(rows, list):
        return []
    best: List[str] = []
    for r in rows:
        if not isinstance(r, dict) or r.get("_header_only") or r.get("_explicit_empty"):
            continue
        keys = _table_row_header_keys(r)
        if len(keys) > len(best):
            best = keys
    return best


def _revision_header_names(rows: Any) -> List[str]:
    """从变更栏抽取表头列名（仅表头占位或数据行的列 key）。

    优先 ``_header_only`` 行的 ``_headers``；若无占位但有数据行，则用首行业务列名作表头。
    无任何变更内容时返回空（不参与表头指标）。
    """
    if not isinstance(rows, list):
        return []
    for r in rows:
        if not isinstance(r, dict):
            continue
        if r.get("_header_only"):
            headers = r.get("_headers")
            if isinstance(headers, list) and headers:
                return [str(h).strip() for h in headers if str(h).strip()]
            # 兼容旧假空行：各业务列为 key、值为空
            keys = _table_row_header_keys(r)
            if keys:
                return keys
    # 有数据行时用首行列名作为表头（与「有内容变更」共存）
    for r in rows:
        if not isinstance(r, dict) or r.get("_header_only") or r.get("_explicit_empty"):
            continue
        keys = _table_row_header_keys(r)
        if keys:
            return keys
    return []


def _header_name_multiset_prf(
    gt_headers: Sequence[str],
    pred_headers: Sequence[str],
) -> Dict[str, Any]:
    """表头列名无序集合 micro P/R（软归一列名）。两侧皆空 → 不计（tp=fp=fn=0）。"""
    from collections import Counter

    def _keys(hs: Sequence[str]) -> List[str]:
        out: List[str] = []
        for h in hs:
            sk = _soft_table_header(h)
            if sk:
                out.append(sk)
        return out

    gk = _keys(gt_headers)
    pk = _keys(pred_headers)
    if not gk and not pk:
        block = _prf(0, 0, 0)
        block.update(
            {
                "unit": "header_name",
                "gt_headers": list(gt_headers),
                "pred_headers": list(pred_headers),
                "over_detected": [],
                "under_detected": [],
            }
        )
        return block
    gc = Counter(gk)
    pc = Counter(pk)
    tp = sum((gc & pc).values())
    fp = sum((pc - gc).values())
    fn = sum((gc - pc).values())
    block = _prf(tp, fp, fn)
    # 还原展示名：软键 → 优先真值原文
    soft_to_gt = {_soft_table_header(h): h for h in gt_headers if _soft_table_header(h)}
    soft_to_pred = {_soft_table_header(h): h for h in pred_headers if _soft_table_header(h)}
    over = [soft_to_pred.get(k, k) for k in (pc - gc).elements()]
    under = [soft_to_gt.get(k, k) for k in (gc - pc).elements()]
    block.update(
        {
            "unit": "header_name",
            "gt_headers": list(gt_headers),
            "pred_headers": list(pred_headers),
            "over_detected": over,
            "under_detected": under,
        }
    )
    return block


def _tech_tokens(rows: Any) -> List[str]:
    out: List[str] = []
    if not isinstance(rows, list):
        return out
    for r in rows:
        if isinstance(r, str):
            t = _norm_field_text(r)
        elif isinstance(r, dict):
            t = _norm_field_text(r.get("text"))
        else:
            continue
        if t:
            out.append(t)
    return out


def _norm_tech_key(s: str) -> str:
    """技术要求比对键：去空白/常见标点、统一大小写与乘号，忽略 OCR/排版噪声。

    例：「调质处理 HB215-255」↔「调质处理HB215-255」；
    「63Kg/cm²，…」↔「63kg/cm²…」；「1×45°」↔「1x45°」；
    「其余√」/「其余 6.3」↔「其余6.3」；
    「GB/T 1804—m」↔「GB/T 1804-m」；「Ø120」↔「φ120」。
    """
    t = str(s or "").strip().lower()
    for a, b in (
        ("×", "x"),
        ("✕", "x"),
        ("✖", "x"),
        ("＊", "x"),
        ("*", "x"),
        ("ｘ", "x"),
        ("Ｘ", "x"),
        ("²", "2"),
        ("₂", "2"),
        ("℃", "c"),
        ("√", ""),
        ("✓", ""),
        ("✔", ""),
        ("△", ""),
        ("▲", ""),
        ("▽", ""),
        ("▼", ""),
        # 破折号/连接号统一为半角 -
        ("—", "-"),
        ("–", "-"),
        ("－", "-"),
        ("−", "-"),
        ("‐", "-"),
        # 直径符统一为 φ（lower 后 Φ→φ，其余变体仍需显式归一）
        ("φ", "φ"),
        ("Φ", "φ"),
        ("ø", "φ"),
        ("Ø", "φ"),
        ("∅", "φ"),
        ("⌀", "φ"),
    ):
        t = t.replace(a, b)
    t = re.sub(r"[\s\u3000]+", "", t)
    # 常见中英文标点（含全角）；斜杠保留语义较弱，去掉后 kgcm2 仍可对齐
    t = re.sub(r"[，,。．\.；;：:、！!？?\"'“”‘’（）()\[\]【】<>《》/／\\|]+", "", t)
    return t


def _tech_match_detail(
    gt_items: Sequence[str],
    pred_items: Sequence[str],
    *,
    format_item: Callable[[Any], str],
) -> Dict[str, Any]:
    """技术要求句配对：软归一 1:1，再尝试断行合并（多句拼一句）。

    - 空白/大小写/×·x/常见标点差异 → 仍算 TP（避免「肉眼一样」的多检+漏检）
    - 推理拆成多行、真值写一行（或反过来）且软键拼接相等 → 算 1 个 TP，拆分行不记 FP
    """
    gt = [str(x) for x in gt_items]
    pred = [str(x) for x in pred_items]
    gt_keys = [_norm_tech_key(x) for x in gt]
    pred_keys = [_norm_tech_key(x) for x in pred]
    used_g: set = set()
    used_p: set = set()
    pred_verdicts: List[Dict[str, Any]] = [{"verdict": "pending"} for _ in pred]
    gt_verdicts: List[Dict[str, Any]] = [{"verdict": "pending"} for _ in gt]
    tp = 0

    # 1) 软键 1:1
    for i, pk in enumerate(pred_keys):
        if not pk:
            continue
        for j, gk in enumerate(gt_keys):
            if j in used_g or not gk:
                continue
            if pk == gk:
                tp += 1
                used_g.add(j)
                used_p.add(i)
                pred_verdicts[i] = {"verdict": "tp", "pair_idx": j, "match": "soft"}
                gt_verdicts[j] = {"verdict": "tp", "pair_idx": i, "match": "soft"}
                break

    def _concat_match(*, many_side: str) -> None:
        """many_side='pred'：多条推理拼一条真值；'gt'：多条真值拼一条推理。"""
        nonlocal tp
        changed = True
        while changed:
            changed = False
            if many_side == "pred":
                free_many = [i for i in range(len(pred)) if i not in used_p and pred_keys[i]]
                free_one = [j for j in range(len(gt)) if j not in used_g and gt_keys[j]]
                many_keys, one_keys = pred_keys, gt_keys
            else:
                free_many = [j for j in range(len(gt)) if j not in used_g and gt_keys[j]]
                free_one = [i for i in range(len(pred)) if i not in used_p and pred_keys[i]]
                many_keys, one_keys = gt_keys, pred_keys

            best: Optional[Tuple[int, int, int, List[int]]] = None
            for one_idx in free_one:
                target = one_keys[one_idx]
                for a in range(len(free_many)):
                    acc = ""
                    for b in range(a, len(free_many)):
                        acc += many_keys[free_many[b]]
                        if len(acc) > len(target):
                            break
                        span = b - a + 1
                        if span >= 2 and acc == target:
                            cand = (span, a, one_idx, free_many[a : b + 1])
                            if best is None or cand[0] < best[0] or (
                                cand[0] == best[0] and cand[1] < best[1]
                            ):
                                best = cand
                            break
            if not best:
                return
            _span, _a, one_idx, many_idxs = best
            tp += 1
            if many_side == "pred":
                used_g.add(one_idx)
                for i in many_idxs:
                    used_p.add(i)
                    pred_verdicts[i] = {
                        "verdict": "tp",
                        "pair_idx": one_idx,
                        "match": "pred_concat",
                    }
                gt_verdicts[one_idx] = {
                    "verdict": "tp",
                    "pair_idx": many_idxs[0],
                    "match": "pred_concat",
                    "pred_idxs": list(many_idxs),
                }
            else:
                used_p.add(one_idx)
                for j in many_idxs:
                    used_g.add(j)
                    gt_verdicts[j] = {
                        "verdict": "tp",
                        "pair_idx": one_idx,
                        "match": "gt_concat",
                    }
                pred_verdicts[one_idx] = {
                    "verdict": "tp",
                    "pair_idx": many_idxs[0],
                    "match": "gt_concat",
                    "gt_idxs": list(many_idxs),
                }
            changed = True

    _concat_match(many_side="pred")
    _concat_match(many_side="gt")

    over = [format_item(pred[i]) for i in range(len(pred)) if i not in used_p]
    under = [format_item(gt[j]) for j in range(len(gt)) if j not in used_g]
    for i in range(len(pred)):
        if i not in used_p:
            pred_verdicts[i] = {"verdict": "over"}
    for j in range(len(gt)):
        if j not in used_g:
            gt_verdicts[j] = {"verdict": "under"}

    fp = len(over)
    fn = len(under)
    block = _prf(tp, fp, fn)
    block.update(
        {
            "wrong_n": 0,
            "fp_over": fp,
            "fn_under": fn,
            "over_detected": over,
            "under_detected": under,
            "wrong_detected": [],
            "pred_verdicts": pred_verdicts,
            "gt_verdicts": gt_verdicts,
            "pred_tokens": list(pred),
            "gt_tokens": list(gt),
        }
    )
    return block


def _format_tech_token(tok: str) -> str:
    s = str(tok or "")
    return s if len(s) <= 80 else s[:77] + "…"


def _format_title_token(tok: Tuple[str, str]) -> str:
    lab, val = tok
    lab_s = lab or "（空label）"
    val_s = val if val else "—"
    return f"{lab_s} = {val_s}"


def _format_table_token(tok: Tuple[Tuple[str, str], ...]) -> str:
    parts = [f"{k}:{v if v else '—'}" for k, v in tok[:8]]
    extra = f" …+{len(tok) - 8}" if len(tok) > 8 else ""
    # 用 ASCII 分隔，避免控制字符在前端显示为 ☒
    return "{ " + " | ".join(parts) + extra + " }"


def _soft_label(s: str) -> str:
    """标题栏 label 软归一：去空白与常见括号，便于「质量(Kg」↔「质量(Kg)」配对为错检。"""
    return re.sub(r"[\s\(\)（）\[\]【】<>《》]", "", str(s or ""))


# 明细/变更：列值一致比例 > 0.5 才配对为错检（对齐目标检测「类错」）
_TABLE_WRONG_AGREE_THRESH = 0.5


def _table_row_column_agreement(
    pred_tok: Tuple[Tuple[str, str], ...],
    gt_tok: Tuple[Tuple[str, str], ...],
) -> float:
    """按列序对齐后的值一致比例；分母取较长一侧（列数差也扣分）。"""
    pv = _table_row_values(pred_tok)
    gv = _table_row_values(gt_tok)
    n = max(len(pv), len(gv))
    if n == 0:
        return 0.0
    hit = 0
    for i in range(min(len(pv), len(gv))):
        if pv[i] == gv[i]:
            hit += 1
    return hit / n


def _title_tokens_equal(a: Tuple[str, str], b: Tuple[str, str]) -> bool:
    return _field_match_key(a[0]) == _field_match_key(b[0]) and _field_match_key(
        a[1]
    ) == _field_match_key(b[1])


def _cell_slot_delta(pred_val: Any, gt_val: Any, *, key_fn: Callable[[Any], str]) -> Tuple[int, int, int]:
    """单格比对：返回 (tp, fp, fn)。双侧空 → 不计；同键 → TP；仅一侧有 → FP/FN；双侧异 → 1 FP + 1 FN。"""
    pk = key_fn(pred_val)
    gk = key_fn(gt_val)
    if not pk and not gk:
        return 0, 0, 0
    if pk == gk:
        return 1, 0, 0
    if pk and gk:
        return 0, 1, 1
    if pk:
        return 0, 1, 0
    return 0, 0, 1


def _accumulate_cell(acc: List[int], delta: Tuple[int, int, int]) -> None:
    acc[0] += int(delta[0])
    acc[1] += int(delta[1])
    acc[2] += int(delta[2])


def _title_cell_metrics(
    pred: Sequence[Tuple[str, str]],
    gt: Sequence[Tuple[str, str]],
    pred_verdicts: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """标题/附加：以 label、value 两格为最小单位（行级错检时仍可保留正确格为 TP）。"""
    acc = [0, 0, 0]  # tp, fp, fn
    used_g: set = set()
    for i, p in enumerate(pred):
        verdict = (pred_verdicts[i] if i < len(pred_verdicts) else {}).get("verdict")
        pl, pv = p
        if verdict in ("tp", "wrong"):
            j = (pred_verdicts[i] or {}).get("pair_idx")
            if isinstance(j, int) and 0 <= j < len(gt):
                used_g.add(j)
                gl, gv = gt[j]
                _accumulate_cell(acc, _cell_slot_delta(pl, gl, key_fn=_field_match_key))
                _accumulate_cell(acc, _cell_slot_delta(pv, gv, key_fn=_field_match_key))
            else:
                _accumulate_cell(acc, _cell_slot_delta(pl, "", key_fn=_field_match_key))
                _accumulate_cell(acc, _cell_slot_delta(pv, "", key_fn=_field_match_key))
            continue
        # over / pending
        _accumulate_cell(acc, _cell_slot_delta(pl, "", key_fn=_field_match_key))
        _accumulate_cell(acc, _cell_slot_delta(pv, "", key_fn=_field_match_key))
    for j, g in enumerate(gt):
        if j in used_g:
            continue
        gl, gv = g
        _accumulate_cell(acc, _cell_slot_delta("", gl, key_fn=_field_match_key))
        _accumulate_cell(acc, _cell_slot_delta("", gv, key_fn=_field_match_key))
    block = _prf(acc[0], acc[1], acc[2])
    block["unit"] = "cell"
    return block


def _table_cell_metrics(
    pred: Sequence[Tuple[Tuple[str, str], ...]],
    gt: Sequence[Tuple[Tuple[str, str], ...]],
    pred_verdicts: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """明细/变更：行配对后按列序逐格计 P/R（一行一格错不影响其它格 TP）。"""
    acc = [0, 0, 0]
    used_g: set = set()

    def _row_cells(
        pred_tok: Optional[Tuple[Tuple[str, str], ...]],
        gt_tok: Optional[Tuple[Tuple[str, str], ...]],
    ) -> None:
        pv = _table_row_values(pred_tok) if pred_tok is not None else []
        gv = _table_row_values(gt_tok) if gt_tok is not None else []
        n = max(len(pv), len(gv))
        for i in range(n):
            _accumulate_cell(
                acc,
                _cell_slot_delta(
                    pv[i] if i < len(pv) else "",
                    gv[i] if i < len(gv) else "",
                    key_fn=lambda x: str(x or ""),
                ),
            )

    for i, p in enumerate(pred):
        verdict = (pred_verdicts[i] if i < len(pred_verdicts) else {}).get("verdict")
        if verdict in ("tp", "wrong"):
            j = (pred_verdicts[i] or {}).get("pair_idx")
            if isinstance(j, int) and 0 <= j < len(gt):
                used_g.add(j)
                _row_cells(p, gt[j])
            else:
                _row_cells(p, None)
            continue
        _row_cells(p, None)
    for j, g in enumerate(gt):
        if j in used_g:
            continue
        _row_cells(None, g)
    block = _prf(acc[0], acc[1], acc[2])
    block["unit"] = "cell"
    return block



def _title_cell_diffs(pred: Tuple[str, str], gt: Tuple[str, str]) -> List[Dict[str, Any]]:
    """标题/附加错检时：标出 label / value 哪一侧不一致。"""
    pl, pv = pred
    gl, gv = gt
    diffs: List[Dict[str, Any]] = []
    if _field_match_key(pl) != _field_match_key(gl):
        diffs.append({"key": "label", "pred": pl or "", "gt": gl or ""})
    if _field_match_key(pv) != _field_match_key(gv):
        diffs.append({"key": "value", "pred": pv or "", "gt": gv or ""})
    return diffs


def _table_row_cell_diffs(
    pred_tok: Tuple[Tuple[str, str], ...],
    gt_tok: Tuple[Tuple[str, str], ...],
) -> List[Dict[str, Any]]:
    """明细/变更错检时：按列序列出值不一致（或缺漏）的格（展示仍带两侧列名）。"""
    n = max(len(pred_tok), len(gt_tok))
    diffs: List[Dict[str, Any]] = []
    for i in range(n):
        pk, pv = pred_tok[i] if i < len(pred_tok) else ("", "")
        gk, gv = gt_tok[i] if i < len(gt_tok) else ("", "")
        pvn = _norm_table_cell_match_key(pv)
        gvn = _norm_table_cell_match_key(gv)
        if pvn == gvn:
            continue
        display = gk or pk or f"列{i + 1}"
        if gk and pk and gk != pk:
            display = f"{gk}/{pk}"
        diffs.append(
            {
                "key": display,
                "pred": str(pv or "") if i < len(pred_tok) else "",
                "gt": str(gv or "") if i < len(gt_tok) else "",
            }
        )
    return diffs


def _format_cell_diffs_brief(diffs: Sequence[Dict[str, Any]]) -> str:
    if not diffs:
        return ""
    parts = []
    for d in diffs[:6]:
        k = d.get("key") or "?"
        parts.append(f"{k}:「{d.get('pred') or '—'}」≠「{d.get('gt') or '—'}」")
    extra = f" …+{len(diffs) - 6}" if len(diffs) > 6 else ""
    return "；".join(parts) + extra

def _title_match_detail(
    gt_items: Sequence[Tuple[str, str]],
    pred_items: Sequence[Tuple[str, str]],
    *,
    format_item: Callable[[Any], str],
) -> Dict[str, Any]:
    """标题栏键值对配对。

    - 键与值都一致（纯中文忽略空白）→ TP
    - 软 label 相同，或 value 相同（能配对）但整体不完全一致 → 错检
      （列表单独展示；P/R 按目标检测类错口径各计 1 FP + 1 FN）
    - 两侧都对不上 → 推理多检 / 真值漏检
    """
    gt = list(gt_items)
    pred = list(pred_items)
    used_g: set = set()
    used_p: set = set()
    tp = 0
    wrong: List[str] = []
    pred_verdicts: List[Dict[str, Any]] = [{"verdict": "pending"} for _ in pred]
    gt_verdicts: List[Dict[str, Any]] = [{"verdict": "pending"} for _ in gt]

    # 1) TP（纯中文键/值忽略空格）
    for i, p in enumerate(pred):
        for j, g in enumerate(gt):
            if j in used_g:
                continue
            if _title_tokens_equal(p, g):
                tp += 1
                used_g.add(j)
                used_p.add(i)
                pred_verdicts[i] = {"verdict": "tp", "pair_idx": j}
                gt_verdicts[j] = {"verdict": "tp", "pair_idx": i}
                break

    # 2) 单侧可对上 → 错检（优先软 label，其次同 value）
    for i, p in enumerate(pred):
        if i in used_p:
            continue
        pl, pv = p
        soft_p = _soft_label(pl)
        best_j: Optional[int] = None
        # 先软 label
        if soft_p:
            for j, g in enumerate(gt):
                if j in used_g:
                    continue
                if _soft_label(g[0]) == soft_p:
                    best_j = j
                    break
        # 再同 value（非空；纯中文忽略空格）
        if best_j is None and _field_match_key(pv):
            pv_key = _field_match_key(pv)
            for j, g in enumerate(gt):
                if j in used_g:
                    continue
                if _field_match_key(g[1]) == pv_key:
                    best_j = j
                    break
        if best_j is None:
            continue
        g = gt[best_j]
        gl, gv = g
        cell_diffs = _title_cell_diffs(p, g)
        brief = _format_cell_diffs_brief(cell_diffs)
        if _field_match_key(pl) == _field_match_key(gl):
            wrong.append(f"{pl or '（空label）'}: 推理「{pv or '—'}」≠ 真值「{gv or '—'}」")
        elif _field_match_key(pv) == _field_match_key(gv):
            wrong.append(f"值「{pv or '—'}」: 推理键「{pl or '—'}」≠ 真值键「{gl or '—'}」")
        else:
            wrong.append(
                f"推理「{_format_title_token(p)}」↔ 真值「{_format_title_token(g)}」"
                + (f"（{brief}）" if brief else "")
            )
        used_p.add(i)
        used_g.add(best_j)
        pred_verdicts[i] = {
            "verdict": "wrong",
            "pair_idx": best_j,
            "cell_diffs": cell_diffs,
        }
        gt_verdicts[best_j] = {
            "verdict": "wrong",
            "pair_idx": i,
            "cell_diffs": cell_diffs,
        }

    over = [format_item(pred[i]) for i in range(len(pred)) if i not in used_p]
    under = [format_item(gt[j]) for j in range(len(gt)) if j not in used_g]
    for i in range(len(pred)):
        if i not in used_p:
            pred_verdicts[i] = {"verdict": "over"}
    for j in range(len(gt)):
        if j not in used_g:
            gt_verdicts[j] = {"verdict": "under"}

    fp = len(over) + len(wrong)
    fn = len(under) + len(wrong)
    block = _prf(tp, fp, fn)
    block.update(
        {
            "wrong_n": len(wrong),
            "fp_over": len(over),
            "fn_under": len(under),
            "over_detected": over,
            "under_detected": under,
            "wrong_detected": wrong,
            "pred_verdicts": pred_verdicts,
            "gt_verdicts": gt_verdicts,
            "pred_tokens": [list(x) for x in pred],
            "gt_tokens": [list(x) for x in gt],
            "cell": _title_cell_metrics(pred, gt, pred_verdicts),
        }
    )
    return block


def _table_match_detail(
    gt_items: Sequence[Tuple[Tuple[str, str], ...]],
    pred_items: Sequence[Tuple[Tuple[str, str], ...]],
    *,
    format_item: Callable[[Any], str],
) -> Dict[str, Any]:
    """明细/变更行配对（对齐目标检测：多检/漏检≈框 FP/FN，错检≈类错）。

    - 整行一致（空列忽略；×/x、纯中文空格等软归一）→ TP
    - 共用表头列中 **超过一半** 值一致、但非整行相同 → 错检
      （列表单独展示；P/R 各计 1 FP + 1 FN）
    - 连一半都对不上 → 当作对不上，记多检 / 漏检
    """
    gt = list(gt_items)
    pred = list(pred_items)
    used_g: set = set()
    used_p: set = set()
    tp = 0
    wrong: List[str] = []
    pred_verdicts: List[Dict[str, Any]] = [{"verdict": "pending"} for _ in pred]
    gt_verdicts: List[Dict[str, Any]] = [{"verdict": "pending"} for _ in gt]

    for i, p in enumerate(pred):
        for j, g in enumerate(gt):
            if j in used_g:
                continue
            if _table_tokens_equal(p, g):
                tp += 1
                used_g.add(j)
                used_p.add(i)
                pred_verdicts[i] = {"verdict": "tp", "pair_idx": j}
                gt_verdicts[j] = {"verdict": "tp", "pair_idx": i}
                break

    # 贪心：按列一致比例从高到低配对；仅 > 阈值记错检
    candidates: List[Tuple[float, int, int]] = []
    for i, p in enumerate(pred):
        if i in used_p:
            continue
        for j, g in enumerate(gt):
            if j in used_g:
                continue
            agree = _table_row_column_agreement(p, g)
            if agree > _TABLE_WRONG_AGREE_THRESH:
                candidates.append((agree, i, j))
    candidates.sort(key=lambda x: (-x[0], x[1], x[2]))
    for agree, i, j in candidates:
        if i in used_p or j in used_g:
            continue
        p, g = pred[i], gt[j]
        cell_diffs = _table_row_cell_diffs(p, g)
        brief = _format_cell_diffs_brief(cell_diffs)
        wrong.append(
            f"列一致 {agree:.0%} · 错格[{brief or '—'}]: 推理{format_item(p)} ↔ 真值{format_item(g)}"
        )
        used_p.add(i)
        used_g.add(j)
        pred_verdicts[i] = {
            "verdict": "wrong",
            "pair_idx": j,
            "agree": agree,
            "cell_diffs": cell_diffs,
        }
        gt_verdicts[j] = {
            "verdict": "wrong",
            "pair_idx": i,
            "agree": agree,
            "cell_diffs": cell_diffs,
        }

    over = [format_item(pred[i]) for i in range(len(pred)) if i not in used_p]
    under = [format_item(gt[j]) for j in range(len(gt)) if j not in used_g]
    for i in range(len(pred)):
        if i not in used_p:
            pred_verdicts[i] = {"verdict": "over"}
    for j in range(len(gt)):
        if j not in used_g:
            gt_verdicts[j] = {"verdict": "under"}

    fp = len(over) + len(wrong)
    fn = len(under) + len(wrong)
    block = _prf(tp, fp, fn)
    block.update(
        {
            "wrong_n": len(wrong),
            "fp_over": len(over),
            "fn_under": len(under),
            "over_detected": over,
            "under_detected": under,
            "wrong_detected": wrong,
            "pred_verdicts": pred_verdicts,
            "gt_verdicts": gt_verdicts,
            "pred_tokens": [[list(c) for c in x] for x in pred],
            "gt_tokens": [[list(c) for c in x] for x in gt],
            "cell": _table_cell_metrics(pred, gt, pred_verdicts),
        }
    )
    return block


def _multiset_prf(
    gt_items: Sequence[Any],
    pred_items: Sequence[Any],
    *,
    format_item: Optional[Callable[[Any], str]] = None,
    kind: str = "item",
) -> Dict[str, Any]:
    from collections import Counter

    fmt = format_item or (lambda x: str(x))
    if kind == "title":
        return _title_match_detail(
            [x for x in gt_items if isinstance(x, tuple) and len(x) == 2],
            [x for x in pred_items if isinstance(x, tuple) and len(x) == 2],
            format_item=fmt,
        )
    if kind == "table":
        return _table_match_detail(
            [x for x in gt_items if isinstance(x, tuple)],
            [x for x in pred_items if isinstance(x, tuple)],
            format_item=fmt,
        )
    if kind == "tech":
        return _tech_match_detail(
            [str(x) for x in gt_items],
            [str(x) for x in pred_items],
            format_item=fmt,
        )

    gc = Counter(gt_items)
    pc = Counter(pred_items)
    tp = sum((gc & pc).values())
    fp = sum((pc - gc).values())
    fn = sum((gc - pc).values())
    block = _prf(tp, fp, fn)
    over = [fmt(x) for x in (pc - gc).elements()]
    under = [fmt(x) for x in (gc - pc).elements()]
    pred_list = list(pred_items)
    gt_list = list(gt_items)
    used_g: set = set()
    pred_verdicts: List[Dict[str, Any]] = []
    for p in pred_list:
        matched = False
        for j, g in enumerate(gt_list):
            if j in used_g:
                continue
            if g == p:
                used_g.add(j)
                pred_verdicts.append({"verdict": "tp", "pair_idx": j})
                matched = True
                break
        if not matched:
            pred_verdicts.append({"verdict": "over"})
    gt_verdicts: List[Dict[str, Any]] = []
    for j, g in enumerate(gt_list):
        if j in used_g:
            gt_verdicts.append({"verdict": "tp"})
        else:
            gt_verdicts.append({"verdict": "under"})
    block.update(
        {
            "wrong_n": 0,
            "over_detected": over,
            "under_detected": under,
            "wrong_detected": [],
            "pred_verdicts": pred_verdicts,
            "gt_verdicts": gt_verdicts,
            "pred_tokens": list(pred_list),
            "gt_tokens": list(gt_list),
        }
    )
    return block


def score_gt_e_areas(
    gt_areas: Optional[Dict[str, Any]],
    pred_areas: Optional[Dict[str, Any]],
    *,
    gt_source: str = "effective",
) -> Dict[str, Any]:
    """GT-E：字段/行级 micro P/R，并附标题/附加/明细/变更的格子级 P/R。

    - title_block：键值对；能配对但键/值有差 → 错检（≈类错）；对不上 → 多检/漏检（≈框 FP/FN）
    - bom / revisions **正文**：按列序比值（列名不参与正文）；整行精确 → TP；
      列序一致比例 >50% → 错检；否则多检/漏检
    - bom.header / revisions.header：列名集合 micro，与正文分离，不计入区域主 F1 / 整图 micro
    - technical_requirements：软归一整句匹配（去空白/大小写/×·x/常见标点）；
      断行合并（多句拼一句）也算 TP，避免「肉眼相同」的多检+漏检
    - cell（标题/附加/明细/变更）：在行/KV 配对基础上按格子计 TP/FP/FN

    列表上错检与多检/漏检分开展示；P/R 中每条错检按类错计 1 FP + 1 FN（与目标检测一致）。
    """
    gt = gt_areas if isinstance(gt_areas, dict) else {}
    pred = pred_areas if isinstance(pred_areas, dict) else {}
    by_area: Dict[str, Dict[str, Any]] = {
        TAG_TITLE: _multiset_prf(
            _title_block_tokens(gt.get(TAG_TITLE)),
            _title_block_tokens(pred.get(TAG_TITLE)),
            format_item=_format_title_token,
            kind="title",
        ),
        TAG_BOM: _multiset_prf(
            _bom_rev_tokens(gt.get(TAG_BOM)),
            _bom_rev_tokens(pred.get(TAG_BOM)),
            format_item=_format_table_token,
            kind="table",
        ),
        TAG_REVISIONS: _multiset_prf(
            _bom_rev_tokens(gt.get(TAG_REVISIONS)),
            _bom_rev_tokens(pred.get(TAG_REVISIONS)),
            format_item=_format_table_token,
            kind="table",
        ),
        TAG_TECH: _multiset_prf(
            _tech_tokens(gt.get(TAG_TECH)),
            _tech_tokens(pred.get(TAG_TECH)),
            format_item=_format_tech_token,
            kind="tech",
        ),
        TAG_ADDITIONAL: _multiset_prf(
            _title_block_tokens(gt.get(TAG_ADDITIONAL)),
            _title_block_tokens(pred.get(TAG_ADDITIONAL)),
            format_item=_format_title_token,
            kind="title",
        ),
    }
    # 表头列名指标（与内容行分离；不计入 by_area 主 F1 / 整图 micro）
    bom_header = _header_name_multiset_prf(
        _bom_header_names(gt.get(TAG_BOM)),
        _bom_header_names(pred.get(TAG_BOM)),
    )
    rev_header = _header_name_multiset_prf(
        _revision_header_names(gt.get(TAG_REVISIONS)),
        _revision_header_names(pred.get(TAG_REVISIONS)),
    )
    by_area[TAG_BOM]["header"] = bom_header
    by_area[TAG_REVISIONS]["header"] = rev_header

    tp = sum(int(b["tp"]) for b in by_area.values())
    fp = sum(int(b["fp"]) for b in by_area.values())
    fn = sum(int(b["fn"]) for b in by_area.values())
    wrong_n = sum(int(b.get("wrong_n") or 0) for b in by_area.values())
    cell_keys = (TAG_TITLE, TAG_BOM, TAG_REVISIONS, TAG_ADDITIONAL)
    cell_tp = sum(int((by_area[k].get("cell") or {}).get("tp") or 0) for k in cell_keys)
    cell_fp = sum(int((by_area[k].get("cell") or {}).get("fp") or 0) for k in cell_keys)
    cell_fn = sum(int((by_area[k].get("cell") or {}).get("fn") or 0) for k in cell_keys)
    cell_micro = _prf(cell_tp, cell_fp, cell_fn)
    cell_micro["unit"] = "cell"
    header_micro = {
        "tp": int(bom_header.get("tp") or 0) + int(rev_header.get("tp") or 0),
        "fp": int(bom_header.get("fp") or 0) + int(rev_header.get("fp") or 0),
        "fn": int(bom_header.get("fn") or 0) + int(rev_header.get("fn") or 0),
        "unit": "header_name",
        "scope": "bom+revisions",
        "bom": bom_header,
        "revisions": rev_header,
    }
    header_micro.update(
        _prf(
            int(header_micro["tp"]),
            int(header_micro["fp"]),
            int(header_micro["fn"]),
        )
    )
    total = _prf(tp, fp, fn)
    total.update(
        {
            "by_area": by_area,
            "gt_source": gt_source,
            "unit": "field_or_row",
            "wrong_n": wrong_n,
            "cell": cell_micro,
            "header": header_micro,
            "over_detected": [f"[{k}] {x}" for k, b in by_area.items() for x in (b.get("over_detected") or [])],
            "under_detected": [f"[{k}] {x}" for k, b in by_area.items() for x in (b.get("under_detected") or [])],
            "wrong_detected": [f"[{k}] {x}" for k, b in by_area.items() for x in (b.get("wrong_detected") or [])],
            "note": (
                "评价推理（≈目标检测）：多检/漏检≈框 FP/FN；"
                "错检≈类错（标题栏键值可配对，或明细/变更列序值一致>50%）；"
                "明细/变更正文按列序比值、列名另计 header；"
                "技术要求按软归一+断行合并计 TP；"
                "列表分开展示，但每条错检计入 1 FP + 1 FN 以影响 P/R；"
                "另附 cell：标题/附加/明细/变更按格子 micro；"
                "bom.header / revisions.header：表头列名 micro（不计入主 F1）"
            ),
        }
    )
    return total
