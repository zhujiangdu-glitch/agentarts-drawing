"""GT-G 标注细类（VLM 参数）录入。

宇宙来自 ``gt/instances.json``（GT-B）；细类写入
``instances[].attributes.tolerance_feature`` 与 ``gt/annotation_vlm.json``。
可选用 Run pred 的 ``vlm_json.feature`` 预填，人工确认后保存。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from eval_console_service.gt_instances import bbox_iou, normalize_class_id

# 与 audit_engine geometric_tolerance.GDT_FEATURE_LABEL_TO_VALUE 对齐
GDT_FEATURE_LABEL_TO_VALUE: Dict[str, str] = {
    "直线度": "straightness",
    "平面度": "flatness",
    "圆度": "roundness",
    "圆柱度": "cylindricity",
    "线轮廓度": "profile_of_line",
    "面轮廓度": "profile_of_surface",
    "平行度": "parallelism",
    "垂直度": "perpendicularity",
    "倾斜度": "angularity",
    "位置度": "position",
    "同轴度": "concentricity",
    "对称度": "symmetry",
    "圆跳动": "circular_runout",
    "全跳动": "total_runout",
}

GDT_FEATURE_VALUE_TO_LABEL: Dict[str, str] = {v: k for k, v in GDT_FEATURE_LABEL_TO_VALUE.items()}

GDT_FEATURE_OPTIONS: List[Dict[str, str]] = [
    {"value": v, "label_zh": zh} for zh, v in GDT_FEATURE_LABEL_TO_VALUE.items()
]

# 需要细类下拉的粗类
SUBTYPE_CLASS_IDS = frozenset({"geometric_tolerance", "gdt"})

DEFAULT_PREFILL_IOU = 0.5


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalize_tolerance_feature(raw: Any) -> str:
    """中文特征名或 enum value → schema enum（如 perpendicularity）。"""
    name = str(raw or "").strip()
    if not name:
        return ""
    if name in GDT_FEATURE_VALUE_TO_LABEL:
        return name
    if name in GDT_FEATURE_LABEL_TO_VALUE:
        return GDT_FEATURE_LABEL_TO_VALUE[name]
    low = name.lower().replace("-", "_").replace(" ", "_")
    if low in GDT_FEATURE_VALUE_TO_LABEL:
        return low
    for label, value in GDT_FEATURE_LABEL_TO_VALUE.items():
        if label in name or name in label:
            return value
    return ""


def feature_label_zh(value: str) -> str:
    v = normalize_tolerance_feature(value)
    return GDT_FEATURE_VALUE_TO_LABEL.get(v, "")


def inst_tolerance_feature(inst: Dict[str, Any]) -> str:
    """从 instance / GT-G 行读取已保存细类。"""
    attrs = inst.get("attributes") if isinstance(inst.get("attributes"), dict) else {}
    for key in ("tolerance_feature", "feature", "annotation_type"):
        raw = attrs.get(key)
        if isinstance(raw, dict):
            raw = raw.get("value") or raw.get("label_zh") or ""
        got = normalize_tolerance_feature(raw)
        if got:
            return got
    for key in ("tolerance_feature", "feature"):
        got = normalize_tolerance_feature(inst.get(key))
        if got:
            return got
    return ""


def extract_feature_from_vlm(vlm_json: Any) -> Tuple[str, str]:
    """从 pred vlm_json 提取 (enum_value, label_zh)。"""
    if not isinstance(vlm_json, dict):
        return "", ""
    for key in ("feature", "tolerance_feature", "gdt_feature", "type"):
        raw = vlm_json.get(key)
        if raw is None:
            continue
        value = normalize_tolerance_feature(raw)
        if value:
            return value, feature_label_zh(value) or str(raw).strip()
    return "", ""


def class_needs_subtype(class_id: str) -> bool:
    cid = normalize_class_id(class_id)
    return cid in SUBTYPE_CLASS_IDS or cid == "geometric_tolerance"


def _pred_bbox(p: Dict[str, Any]) -> Optional[List[float]]:
    bb = p.get("bbox") or p.get("box_page")
    if isinstance(bb, (list, tuple)) and len(bb) >= 4:
        return [float(x) for x in bb[:4]]
    return None


def _match_pred_for_instance(
    inst: Dict[str, Any],
    pred_annotations: Sequence[Dict[str, Any]],
    *,
    iou_thresh: float = DEFAULT_PREFILL_IOU,
) -> Optional[Dict[str, Any]]:
    gb = inst.get("bbox")
    if not isinstance(gb, (list, tuple)) or len(gb) < 4:
        return None
    best: Optional[Dict[str, Any]] = None
    best_iou = iou_thresh
    for p in pred_annotations:
        if not isinstance(p, dict):
            continue
        pb = _pred_bbox(p)
        if not pb:
            continue
        iou = bbox_iou(gb, pb)
        if iou >= best_iou:
            best_iou = iou
            best = p
    return best


def build_gt_g_editor_rows(
    instances_doc: Dict[str, Any],
    pred_annotations: Optional[Sequence[Dict[str, Any]]] = None,
    *,
    iou_thresh: float = DEFAULT_PREFILL_IOU,
) -> List[Dict[str, Any]]:
    """溯源页 GT-G 编辑行：宇宙=GT-B instances，可选 VLM 预填。"""
    preds = [p for p in (pred_annotations or []) if isinstance(p, dict)]
    rows: List[Dict[str, Any]] = []
    for ann in instances_doc.get("annotations") or []:
        if not isinstance(ann, dict):
            continue
        class_id = normalize_class_id(str(ann.get("class_id") or ann.get("class_zh") or ""))
        saved = inst_tolerance_feature(ann)
        prefill_value, prefill_zh = "", ""
        pred_id = ""
        pred = _match_pred_for_instance(ann, preds, iou_thresh=iou_thresh)
        if pred is not None:
            pred_id = str(pred.get("annotation_id") or pred.get("id") or "")
            prefill_value, prefill_zh = extract_feature_from_vlm(pred.get("vlm_json"))
            if not prefill_value and pred.get("vlm_summary"):
                prefill_value = normalize_tolerance_feature(pred.get("vlm_summary"))
                prefill_zh = feature_label_zh(prefill_value)
        needs = class_needs_subtype(class_id)
        rows.append(
            {
                "id": str(ann.get("gt_ann_id") or ""),
                "gt_ann_id": ann.get("gt_ann_id"),
                "class_id": class_id,
                "class_zh": ann.get("class_zh") or class_id,
                "label": ann.get("class_zh") or class_id,
                "bbox": ann.get("bbox"),
                "tolerance_feature": saved,
                "feature_zh": feature_label_zh(saved) if saved else "",
                "prefill_tolerance_feature": prefill_value if needs else "",
                "prefill_feature_zh": prefill_zh if needs else "",
                "pred_ann_id": pred_id,
                "needs_subtype": needs,
                "kind": "gt_g_editor",
            }
        )
    return rows


def merge_subtype_attrs(
    fresh: Dict[str, Any],
    previous: Optional[Dict[str, Any]],
    *,
    iou_thresh: float = 0.9,
) -> Dict[str, Any]:
    """刷新 instances 时保留已录入的细类（按 gt_ann_id，其次 IoU）。"""
    if not isinstance(previous, dict):
        return fresh
    old_anns = [a for a in (previous.get("annotations") or []) if isinstance(a, dict)]
    if not old_anns:
        return fresh
    by_id = {str(a.get("gt_ann_id") or ""): a for a in old_anns if a.get("gt_ann_id")}
    used: set = set()
    for ann in fresh.get("annotations") or []:
        if not isinstance(ann, dict):
            continue
        gid = str(ann.get("gt_ann_id") or "")
        src = by_id.get(gid) if gid else None
        if src is None:
            gb = ann.get("bbox")
            best_i = -1
            best = iou_thresh
            for i, oa in enumerate(old_anns):
                if i in used:
                    continue
                iou = bbox_iou(gb, oa.get("bbox"))
                if iou >= best:
                    best = iou
                    best_i = i
            if best_i >= 0:
                src = old_anns[best_i]
                used.add(best_i)
        if not src:
            continue
        feat = inst_tolerance_feature(src)
        if not feat:
            continue
        attrs = dict(ann.get("attributes") or {}) if isinstance(ann.get("attributes"), dict) else {}
        attrs["tolerance_feature"] = feat
        attrs["feature"] = feature_label_zh(feat)
        ann["attributes"] = attrs
    return fresh


def apply_annotation_vlm_to_instances(
    instances_doc: Dict[str, Any],
    gt_g: Optional[Any],
) -> Dict[str, Any]:
    """把已有 annotation_vlm.json 细类合并进 instances。"""
    if not gt_g:
        return instances_doc
    if isinstance(gt_g, dict):
        items = gt_g.get("annotations") or gt_g.get("items") or []
    elif isinstance(gt_g, list):
        items = gt_g
    else:
        return instances_doc
    by_id: Dict[str, Dict[str, Any]] = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        gid = str(it.get("gt_ann_id") or it.get("id") or "").strip()
        feat = inst_tolerance_feature(it)
        if gid and feat:
            by_id[gid] = it
    if not by_id:
        return instances_doc
    for ann in instances_doc.get("annotations") or []:
        if not isinstance(ann, dict):
            continue
        gid = str(ann.get("gt_ann_id") or "")
        src = by_id.get(gid)
        if not src:
            continue
        feat = inst_tolerance_feature(src)
        if not feat:
            continue
        attrs = dict(ann.get("attributes") or {}) if isinstance(ann.get("attributes"), dict) else {}
        attrs["tolerance_feature"] = feat
        attrs["feature"] = feature_label_zh(feat)
        ann["attributes"] = attrs
    return instances_doc


def apply_gt_g_items(
    instances_doc: Dict[str, Any],
    items: Sequence[Dict[str, Any]],
    *,
    drawing_id: str = "",
    reviewer: str = "eval-expert",
    notes: str = "",
    source_run_id: str = "",
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """按人工录入更新 instances，并生成 annotation_vlm.json 文档。

    Returns
    -------
    (updated_instances, annotation_vlm_doc)
    """
    patch: Dict[str, str] = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        gid = str(it.get("gt_ann_id") or it.get("id") or "").strip()
        if not gid:
            continue
        # 空字符串表示清除细类
        if "tolerance_feature" in it or "feature" in it:
            raw = it.get("tolerance_feature") if "tolerance_feature" in it else it.get("feature")
            patch[gid] = normalize_tolerance_feature(raw)
        elif "feature_zh" in it:
            patch[gid] = normalize_tolerance_feature(it.get("feature_zh"))

    out_anns: List[Dict[str, Any]] = []
    for ann in instances_doc.get("annotations") or []:
        if not isinstance(ann, dict):
            continue
        row = dict(ann)
        gid = str(row.get("gt_ann_id") or "")
        attrs = dict(row.get("attributes") or {}) if isinstance(row.get("attributes"), dict) else {}
        if gid in patch:
            feat = patch[gid]
            if feat:
                attrs["tolerance_feature"] = feat
                attrs["feature"] = feature_label_zh(feat)
            else:
                attrs.pop("tolerance_feature", None)
                attrs.pop("feature", None)
            row["attributes"] = attrs
        out_anns.append(row)

    updated = dict(instances_doc)
    updated["annotations"] = out_anns
    updated["drawing_id"] = drawing_id or instances_doc.get("drawing_id") or ""

    vlm_anns: List[Dict[str, Any]] = []
    for row in out_anns:
        feat = inst_tolerance_feature(row)
        if not feat:
            continue
        vlm_anns.append(
            {
                "gt_ann_id": row.get("gt_ann_id"),
                "class_id": row.get("class_id"),
                "class_zh": row.get("class_zh"),
                "bbox": row.get("bbox"),
                "tolerance_feature": feat,
                "feature": feature_label_zh(feat),
                "attributes": {
                    "tolerance_feature": feat,
                    "feature": feature_label_zh(feat),
                },
            }
        )

    vlm_doc: Dict[str, Any] = {
        "drawing_id": updated.get("drawing_id") or "",
        "source": "gt_g_editor",
        "annotations": vlm_anns,
        "_meta": {
            "reviewer": reviewer,
            "reviewed_at": _utc_now(),
            "notes": notes,
            "source_run_id": source_run_id,
            "filled_n": len(vlm_anns),
            "universe_n": len(out_anns),
        },
    }
    return updated, vlm_doc


def gt_g_present(instances_doc: Optional[Dict[str, Any]], gt_g: Optional[Any] = None) -> bool:
    """GT-G 是否已有有效细类（文件或 instances 属性）。"""
    if isinstance(gt_g, dict) and (gt_g.get("annotations") or gt_g.get("items")):
        for a in gt_g.get("annotations") or gt_g.get("items") or []:
            if isinstance(a, dict) and inst_tolerance_feature(a):
                return True
    if isinstance(gt_g, list):
        for a in gt_g:
            if isinstance(a, dict) and inst_tolerance_feature(a):
                return True
    if isinstance(instances_doc, dict):
        for a in instances_doc.get("annotations") or []:
            if isinstance(a, dict) and inst_tolerance_feature(a):
                return True
    return False
