"""Eval Run：复用 gateway 全链路推理，落盘阶段产物 + 状态。"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from eval_console_service.datasets import DatasetStore
from eval_console_service.coverage import drawing_gt_flags
from eval_console_service.gateway_client import GatewayClient
from eval_console_service.gt_align import (
    build_completeness_report,
    build_expected_audit_plan,
    match_gt_pred_annotations,
)
from eval_console_service.gt_instances import build_instances_from_gt_b
from eval_console_service.gt_vlm import (
    GDT_FEATURE_OPTIONS,
    build_gt_g_editor_rows,
    gt_g_present,
)
from eval_console_service.gt_text import (
    TABLE_TAG_OPTIONS,
    build_expected_text_audit_plan,
    build_table_tag_editor_rows,
    build_text_area_presence_align,
    build_text_audit_completeness,
    normalize_gt_e_payload,
    score_gt_e_areas,
    score_table_tags_from_editor_rows,
    TEXT_AREA_KEYS,
)
from eval_console_service.node_checks import _aggregate_fields_micro
from eval_console_service.oracle_audit import (
    iter_oracle_rule_rows,
    iter_oracle_annotation_rows,
    summarize_oracle_rows,
)
from eval_console_service.gt_annotation_pack import (
    annotations_for_oracle_audit,
    has_annotation_parse_gt,
)
from eval_console_service.latency import classify_failure, latency_from_manifest

try:
    from drawing_review_service.parse.annotation_source import resolve_annotation_display_source
except Exception:  # noqa: BLE001
    resolve_annotation_display_source = None  # type: ignore

try:
    from drawing_review_service.models.schemas import ANNOTATION_CLASS_LABELS
except Exception:  # noqa: BLE001
    ANNOTATION_CLASS_LABELS = {
        "gdt": "形位公差",
        "dimension": "叠放公差尺寸",
        "hole": "复合孔标注",
        "roughness": "表面粗糙度",
    }

GT_C_STATUSES = frozenset({"PASS", "FAIL", "SKIP"})
# 正确率仅计「已送审」：PASS/FAIL；SKIP=未送审，不进分母
GT_C_AUDITED = frozenset({"PASS", "FAIL"})


def _coerce_legacy_skip_result(result: Dict[str, Any]) -> Dict[str, Any]:
    """兼容旧 pred：文案写「跳过审核/无该类别」但仍标 PASS 的，改为 SKIP。

    典型来源：vision 无命中标注时曾返回 PASS +「本图无该类别标注，跳过审核」。
    """
    if not isinstance(result, dict):
        return result
    st = str(result.get("audit_status") or "").upper()
    summary = str(result.get("audit_summary") or "")
    looks_skip = ("跳过审核" in summary) or ("无该类别标注" in summary) or ("无数据行" in summary and "跳过" in summary)
    if st != "PASS" or not looks_skip:
        return result
    out = dict(result)
    out["audit_status"] = "SKIP"
    details = out.get("item_details")
    if isinstance(details, list) and details:
        fixed: List[Dict[str, Any]] = []
        for d in details:
            if not isinstance(d, dict):
                continue
            dd = dict(d)
            reason = str(dd.get("reason") or "")
            if ("跳过" in reason) or ("无该类别" in reason) or not str(dd.get("annotation_id") or "").strip():
                dd["item_status"] = "SKIP"
                dd["status"] = "SKIP"
            fixed.append(dd)
        out["item_details"] = fixed
    return out


# 属性细类兜底中文（优先用产物 attributes_zh）
_ATTR_LABEL_ZH = {
    "dimension_tolerance": "尺寸公差",
    "geometric_tolerance": "形位公差",
    "hole": "孔标注",
    "hole_annotation": "孔标注",
    "roughness": "表面粗糙度",
    "surface_roughness": "表面粗糙度",
    "diameter": "直径标注",
    "thread": "螺纹",
    "radius": "半径标注",
    "chamfer": "倒角",
    "reference_dim": "参考尺寸",
    "detail_view": "局部放大",
    "asymmetric_tolerance": "非对称公差",
    "symmetric_tolerance": "对称公差",
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe_id(s: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_\-]+", "_", s).strip("_")[:64] or uuid.uuid4().hex[:12]


def _rules_hash(rule_ids: List[str], package_ids: List[str]) -> str:
    raw = json.dumps({"packages": package_ids, "rules": sorted(rule_ids)}, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _model_snapshot_for_manifest() -> Dict[str, Any]:
    """创建/重跑时快照当前 LLM/VLM（无 Token），失败不阻断 Run。"""
    try:
        from eval_console_service.model_config import for_manifest

        return for_manifest()
    except Exception as exc:  # noqa: BLE001
        return {"provider_id": "", "error": str(exc)}


def _model_summary_for_list(man: Dict[str, Any]) -> Dict[str, Any]:
    """列表页精简字段。"""
    model = man.get("model") if isinstance(man.get("model"), dict) else {}
    llm = model.get("llm") if isinstance(model.get("llm"), dict) else {}
    vlm = model.get("vlm") if isinstance(model.get("vlm"), dict) else {}
    return {
        "provider_id": str(model.get("provider_id") or ""),
        "llm_model": str(llm.get("model_name") or ""),
        "vlm_model": str(vlm.get("model_name") or ""),
    }


def _normalize_parse_tracks(tracks: Optional[List[str]]) -> Optional[List[str]]:
    """规范化解析轨；None 表示交给 gateway 默认（规则需要且不预跑另一轨由 eval 显式传入）。"""
    if tracks is None:
        return None
    want = set()
    for t in tracks:
        s = str(t or "").strip().lower()
        if s in {"text"}:
            want.add("text")
        elif s in {"annotation", "annotations", "ann"}:
            want.add("annotation")
    out = []
    if "text" in want:
        out.append("text")
    if "annotation" in want:
        out.append("annotation")
    return out or None


PIPELINE_NODES = [
    {"id": "layout", "title": "版面检测", "gt": "A", "stage_dirs": ["layout"]},
    # 打标在 OCR 之前（与 text-extract stage4a 一致）；落盘 gt/table_tags.json → GT-T
    {"id": "table_tags", "title": "table 分类打标", "gt": "T", "stage_dirs": ["layout", "text_fields"]},
    {"id": "text_ocr", "title": "文本区 OCR", "gt": "D", "stage_dirs": ["text_fields", "unified"]},
    {"id": "text_fields", "title": "文本区字段结构化", "gt": "E", "stage_dirs": ["text_fields", "unified"]},
    {"id": "ann_ocr", "title": "标注区 OCR", "gt": "F", "stage_dirs": ["symbols", "unified"]},
    {"id": "symbols", "title": "标注目标检测", "gt": "B", "stage_dirs": ["symbols", "unified"]},
    {"id": "ann_vlm", "title": "标注 VLM 参数", "gt": "G", "stage_dirs": ["symbols", "unified"]},
    {"id": "audit", "title": "模型审核", "gt": "C", "stage_dirs": ["meta", "gateway_job"]},
]

_GT_FILENAME = {
    "A": "layout.json",
    "B": "annotations.json",
    "C": "_audit",
    "D": "text_ocr.json",
    "E": "text_fields.json",
    "F": "annotation_ocr.json",
    "G": "annotation_vlm.json",
}

_STALE_RUNNING_SEC = 120.0


def _track_badge(raw: str, *, updated_at: str = "", now: Optional[float] = None) -> Dict[str, Any]:
    """解析/审核子轨状态 → 前端徽章。"""
    s = str(raw or "pending").lower()
    now = now if now is not None else time.time()
    label_map = {
        "pending": "等待",
        "running": "进行中",
        "done": "已完成",
        "skipped": "已跳过",
        "failed": "失败",
    }
    state = s if s in label_map else "pending"
    badge = {"raw": s, "state": state, "label": label_map.get(state, s)}
    if state == "running" and updated_at:
        try:
            from datetime import datetime

            ts = updated_at.replace("Z", "+00:00")
            dt = datetime.fromisoformat(ts)
            age = now - dt.timestamp()
            badge["age_sec"] = round(age, 1)
            if age > _STALE_RUNNING_SEC:
                badge["state"] = "stale"
                badge["label"] = "长时间未响应"
        except Exception:  # noqa: BLE001
            pass
    return badge


def _layout_region_items(coord_meta: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """GT-A 版面 OCR 裁片（crops）；完整版面见 _layout_detection_items。"""
    items: List[Dict[str, Any]] = []
    for crop in (coord_meta or {}).get("crops") or []:
        xy = crop.get("page_xyxy") or crop.get("source_xyxy")
        if not xy or len(xy) < 4:
            continue
        rt = str(crop.get("region_type") or crop.get("class_name") or "region")
        items.append(
            {
                "id": str(crop.get("crop_id") or ""),
                "label": rt,
                "region_type": rt,
                "class_name": str(crop.get("class_name") or ""),
                "bbox": [float(x) for x in xy[:4]],
                "confidence": crop.get("confidence"),
                "kind": "layout_region",
            }
        )
    return items


_TEXT_AREA_LABELS = {
    "title_block": "标题栏",
    "additional_block": "附加栏",
    "bom": "明细表",
    "revisions": "变更区",
    "technical_requirements": "技术要求",
}


def _layout_detection_items(layout_dets: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """版面 YOLO 检测框：drawing / note / table / 3d_project 等（原图像素坐标）。"""
    rows: List[Dict[str, Any]] = []
    for i, det in enumerate((layout_dets or {}).get("detections") or []):
        if not isinstance(det, dict):
            continue
        bbox = det.get("bbox") or det.get("xyxy") or det.get("page_xyxy")
        if not bbox or len(bbox) < 4:
            continue
        cn = str(det.get("class_name") or det.get("label") or "region")
        rows.append(
            {
                "id": f"layout_det_{i}",
                "label": cn,
                "region_type": cn,
                "class_name": cn,
                "bbox": [float(x) for x in bbox[:4]],
                "confidence": det.get("confidence") or det.get("conf"),
                "kind": "layout_region",
            }
        )
    return rows


def _text_area_region_items(
    coord_meta: Optional[Dict[str, Any]], display_size: tuple
) -> List[Dict[str, Any]]:
    """四块文本区聚合框（0–1000 归一化 → 展示图像素）。"""
    regions = (coord_meta or {}).get("text_area_regions") or {}
    dw, dh = display_size
    if dw <= 0 or dh <= 0:
        return []
    rows: List[Dict[str, Any]] = []
    for area_key, val in regions.items():
        boxes: List[List[float]] = []
        if isinstance(val, list) and len(val) == 4 and all(isinstance(x, (int, float)) for x in val):
            boxes = [val]
        elif isinstance(val, list):
            for item in val:
                if isinstance(item, list) and len(item) == 4:
                    boxes.append([float(x) for x in item])
        label = _TEXT_AREA_LABELS.get(str(area_key), str(area_key))
        for i, box in enumerate(boxes):
            bbox = [box[0] / 1000.0 * dw, box[1] / 1000.0 * dh, box[2] / 1000.0 * dw, box[3] / 1000.0 * dh]
            rows.append(
                {
                    "id": f"text_area_{area_key}_{i}",
                    "label": label,
                    "region_type": str(area_key),
                    "class_name": str(area_key),
                    "bbox": bbox,
                    "kind": "text_area",
                }
            )
    return rows


def _merge_layout_pred_rows(
    coord_meta: Optional[Dict[str, Any]],
    layout_dets: Optional[Dict[str, Any]],
    layout_size: tuple,
    display_size: tuple,
) -> List[Dict[str, Any]]:
    """版面检测 stage 叠加框（须含 drawing / 3d_project 等全类）。

    - 优先完整 YOLO detections；table/note 若有裁片则用 ``page_xyxy`` 替换同名检测框
      （与 OCR 区域对齐），其它类原样保留；
    - 无 detections 时退化为仅裁片（旧 run 缺 layout_dets 时的兼容）；
    - 一律 remap 到展示图坐标系。
    """
    dets_src = layout_dets
    if not (dets_src or {}).get("detections"):
        embedded = (coord_meta or {}).get("layout_detections")
        if isinstance(embedded, dict) and embedded.get("detections"):
            dets_src = embedded
        elif isinstance(embedded, list) and embedded:
            dets_src = {"detections": embedded}
    crops = _remap_rows_bbox(_layout_region_items(coord_meta), layout_size, display_size)
    dets = _remap_rows_bbox(_layout_detection_items(dets_src), layout_size, display_size)
    if not dets:
        return crops
    if not crops:
        return dets
    other = [
        r
        for r in dets
        if str(r.get("class_name") or "").lower() not in ("table", "note")
    ]
    # drawing 等在前，便于与标注轨对照；table/note 裁片随后
    return other + crops


def _table_tag_items(coord_meta: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """table 分类打标行：每块 table/note 裁片一行（tags / 是否跳过 OCR）。"""
    tag_map: Dict[str, List[str]] = {}
    for k, v in ((coord_meta or {}).get("crop_tags") or {}).items():
        if k:
            tag_map[str(k)] = [str(x) for x in (v or [])]
    items: List[Dict[str, Any]] = []
    for crop in (coord_meta or {}).get("crops") or []:
        if not isinstance(crop, dict):
            continue
        rt = str(crop.get("region_type") or crop.get("class_name") or "").lower()
        if rt not in ("table", "note"):
            continue
        cid = str(crop.get("crop_id") or "")
        if not cid:
            continue
        xy = crop.get("page_xyxy") or crop.get("source_xyxy")
        if not xy or len(xy) < 4:
            continue
        tags = tag_map.get(cid) or [str(x) for x in (crop.get("tags") or [])]
        items.append(
            {
                "id": cid,
                "label": cid,
                "region_type": rt,
                "class_name": rt,
                "tags": tags,
                "tags_text": "+".join(tags) if tags else "—",
                "ocr_skipped": bool(crop.get("ocr_skipped")),
                "extract_skipped": bool(crop.get("extract_skipped")),
                "use_dual_panel": crop.get("use_dual_panel"),
                "extract_passes": crop.get("extract_passes") or [],
                "bbox": [float(x) for x in xy[:4]],
                "confidence": crop.get("confidence"),
                "kind": "table_tag",
                "fixed_tag": rt == "note",
            }
        )
    return items


_CONTENT_TABLE_TAGS = frozenset(
    {
        "title_block",
        "bom",
        "bom_body_only",
        "revisions",
        "revisions_header_only",  # 历史细标：读路径归一为 revisions，仍视为内容标签
        "additional_block",
    }
)


def _is_other_table_tags(tags: Sequence[Any]) -> bool:
    """table 打标为 other（演示：归入技术要求展示）；不含标题/明细/变更内容标签。"""
    tset = {str(x).strip() for x in (tags or []) if str(x).strip()}
    if "other" not in tset:
        return False
    return not (tset & _CONTENT_TABLE_TAGS)


def _find_text_coord_page_dirs(stage_dir: Path) -> List[Path]:
    """从 stages/meta 快照或已复制产物推断 text_coord/page_* 目录。"""
    found: List[Path] = []
    seen: set = set()

    def _add(p: Path) -> None:
        try:
            rp = p.resolve()
        except OSError:
            return
        if not rp.is_dir() or str(rp) in seen:
            return
        seen.add(str(rp))
        found.append(rp)

    meta_dir = stage_dir / "meta"
    if meta_dir.is_dir():
        for snap in sorted(meta_dir.glob("*_status.json"), reverse=True):
            try:
                arts = json.loads(snap.read_text(encoding="utf-8")).get("parse_artifacts") or {}
            except (OSError, json.JSONDecodeError):
                continue
            for key in ("text_coord_dir", "text_output_dir"):
                raw = arts.get(key)
                if not raw:
                    continue
                root = Path(str(raw))
                if (root / "stage2_crops").is_dir():
                    _add(root)
                elif root.is_dir():
                    for page in sorted(root.glob("page_*")):
                        if (page / "stage2_crops").is_dir():
                            _add(page)
            merged = arts.get("text_merged_json")
            if merged:
                # .../page_001/final/merged.json → page_001
                page = Path(str(merged)).resolve().parent.parent
                if (page / "stage2_crops").is_dir():
                    _add(page)

    # 评测台物化后的本地副本
    local_crops = stage_dir / "layout" / "crops"
    if local_crops.is_dir():
        _add(local_crops.parent)  # 仅标记；实际读 png 时走 local
    return found


def _materialize_other_crop_asset(
    stage_dir: Path,
    crop_id: str,
    crop_path_name: str = "",
) -> str:
    """把 other 表裁片拷到 stages/layout/crops/，返回相对 stages 的 asset 路径；失败返回空。"""
    dest_dir = stage_dir / "layout" / "crops"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_name = f"{crop_id}.png"
    dest = dest_dir / dest_name
    if dest.is_file():
        return f"layout/crops/{dest_name}"

    candidates: List[Path] = []
    name = (crop_path_name or "").strip() or f"{crop_id}.png"
    for page_dir in _find_text_coord_page_dirs(stage_dir):
        s2 = page_dir / "stage2_crops"
        if s2.is_dir():
            candidates.append(s2 / name)
            candidates.append(s2 / f"{crop_id}.png")
        # page_dir 本身若是 layout（误加）则跳过
    # 兼容：直接在 text_coord 根下
    meta_dir = stage_dir / "meta"
    if meta_dir.is_dir():
        for snap in sorted(meta_dir.glob("*_status.json"), reverse=True):
            try:
                arts = json.loads(snap.read_text(encoding="utf-8")).get("parse_artifacts") or {}
            except (OSError, json.JSONDecodeError):
                continue
            tc = arts.get("text_coord_dir") or arts.get("text_output_dir")
            if not tc:
                continue
            root = Path(str(tc))
            candidates.append(root / "stage2_crops" / name)
            candidates.append(root / "stage2_crops" / f"{crop_id}.png")
            for page in root.glob("page_*"):
                candidates.append(page / "stage2_crops" / name)
                candidates.append(page / "stage2_crops" / f"{crop_id}.png")

    for src in candidates:
        if src.is_file():
            try:
                shutil.copy2(src, dest)
                return f"layout/crops/{dest_name}"
            except OSError:
                continue
    return ""


def _other_as_tech_crop_rows(
    coord_meta: Optional[Dict[str, Any]],
    stage_dir: Path,
) -> List[Dict[str, Any]]:
    """【演示用】other 类型 table 裁片 → 挂到技术要求列表底部的切图行。

    不写入 pred text_areas / 不改 text-extract API；仅评测台字段结构化推理侧展示。
    """
    tag_map: Dict[str, List[str]] = {}
    for k, v in ((coord_meta or {}).get("crop_tags") or {}).items():
        if k:
            tag_map[str(k)] = [str(x) for x in (v or [])]

    rows: List[Dict[str, Any]] = []
    for crop in (coord_meta or {}).get("crops") or []:
        if not isinstance(crop, dict):
            continue
        rt = str(crop.get("region_type") or crop.get("class_name") or "").lower()
        if rt != "table":
            continue
        cid = str(crop.get("crop_id") or "").strip()
        if not cid:
            continue
        tags = tag_map.get(cid) or [str(x) for x in (crop.get("tags") or [])]
        if not _is_other_table_tags(tags):
            continue
        xy = crop.get("page_xyxy") or crop.get("source_xyxy")
        bbox = [float(x) for x in xy[:4]] if xy and len(xy) >= 4 else None
        asset = _materialize_other_crop_asset(
            stage_dir,
            cid,
            str(crop.get("crop_path") or ""),
        )
        rows.append(
            {
                "id": f"other_tech_{cid}",
                "area": "technical_requirements",
                "area_label": "技术要求",
                "field_label": None,
                "field_value": None,
                "text": f"其它表格切图（other）· {cid}",
                "display": "crop_card",
                "kind": "other_tech_crop",
                "bbox": bbox,
                "source_crop": cid,
                "crop_id": cid,
                "crop_asset": asset,
                "tags": list(tags),
                "demo_only": True,
            }
        )
    return rows


def _ocr_line_items(coord_meta: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """GT-D 文本 OCR 行；附带裁片打标 tags；纯 other 跳过 OCR 时仍给出区域占位行。"""
    items: List[Dict[str, Any]] = []
    tag_map: Dict[str, List[str]] = {}
    for k, v in ((coord_meta or {}).get("crop_tags") or {}).items():
        if k:
            tag_map[str(k)] = [str(x) for x in (v or [])]
    crop_by_id: Dict[str, Dict[str, Any]] = {}
    for crop in (coord_meta or {}).get("crops") or []:
        cid = str(crop.get("crop_id") or "")
        if not cid:
            continue
        crop_by_id[cid] = crop
        if crop.get("tags") and cid not in tag_map:
            tag_map[cid] = [str(x) for x in (crop.get("tags") or [])]

    seen_crops: set = set()
    for cid, block in ((coord_meta or {}).get("ocr_data") or {}).items():
        cid_s = str(cid)
        seen_crops.add(cid_s)
        tags = tag_map.get(cid_s) or []
        skipped = bool(block.get("skipped"))
        lines = block.get("lines") or []
        if skipped or not lines:
            crop = crop_by_id.get(cid_s) or {}
            xy = crop.get("page_xyxy") or crop.get("source_xyxy")
            tag_txt = ",".join(tags) if tags else "—"
            label = f"打标:{tag_txt}"
            if skipped:
                label += " · 已跳过OCR"
            items.append(
                {
                    "id": f"{cid_s}_TAG",
                    "label": label,
                    "text": label,
                    "bbox": [float(x) for x in xy[:4]] if xy and len(xy) >= 4 else None,
                    "crop_id": cid_s,
                    "tags": tags,
                    "ocr_skipped": skipped,
                    "kind": "crop_tag",
                    "score": None,
                }
            )
            continue
        for line in lines:
            box = line.get("box_page")
            if not box or len(box) < 4:
                continue
            idx = line.get("index", 0)
            items.append(
                {
                    "id": f"{cid_s}_L{idx}",
                    "label": str(line.get("text") or "")[:64],
                    "text": line.get("text"),
                    "bbox": [float(x) for x in box[:4]],
                    "crop_id": cid_s,
                    "tags": tags,
                    "kind": "ocr_line",
                    "score": line.get("score"),
                }
            )

    # 无 ocr_data 但仍有 tags 的裁片（兜底）
    for cid, crop in crop_by_id.items():
        if cid in seen_crops:
            continue
        tags = tag_map.get(cid) or [str(x) for x in (crop.get("tags") or [])]
        if not tags:
            continue
        xy = crop.get("page_xyxy") or crop.get("source_xyxy")
        tag_txt = ",".join(tags)
        label = f"打标:{tag_txt}"
        if crop.get("ocr_skipped"):
            label += " · 已跳过OCR"
        items.append(
            {
                "id": f"{cid}_TAG",
                "label": label,
                "text": label,
                "bbox": [float(x) for x in xy[:4]] if xy and len(xy) >= 4 else None,
                "crop_id": cid,
                "tags": tags,
                "ocr_skipped": bool(crop.get("ocr_skipped")),
                "kind": "crop_tag",
                "score": None,
            }
        )
    return items


def _crop_bbox_map(coord_meta: Optional[Dict[str, Any]]) -> Dict[str, List[float]]:
    out: Dict[str, List[float]] = {}
    for crop in (coord_meta or {}).get("crops") or []:
        cid = str(crop.get("crop_id") or "")
        xy = crop.get("page_xyxy") or crop.get("source_xyxy")
        if cid and xy and len(xy) >= 4:
            out[cid] = [float(x) for x in xy[:4]]
    return out


def _merge_xyxy(a: Optional[List[float]], b: Optional[List[float]]) -> Optional[List[float]]:
    boxes = [x for x in (a, b) if x and len(x) >= 4]
    if not boxes:
        return None
    if len(boxes) == 1:
        return [float(v) for v in boxes[0][:4]]
    return [
        min(float(x[0]) for x in boxes),
        min(float(x[1]) for x in boxes),
        max(float(x[2]) for x in boxes),
        max(float(x[3]) for x in boxes),
    ]


def _expand_bbox_x_to_crop(
    bb: Optional[List[float]],
    crop_bb: Optional[List[float]],
) -> Optional[List[float]]:
    """明细行：x 扩到所属 table crop 左右边，y 不变。"""
    if not bb or len(bb) < 4:
        return bb
    if not crop_bb or len(crop_bb) < 4:
        return [float(x) for x in bb[:4]]
    return [
        float(crop_bb[0]),
        float(bb[1]),
        float(crop_bb[2]),
        float(bb[3]),
    ]


def _ocr_line_reading_key(ln: Dict[str, Any]) -> Tuple[float, float, int]:
    box = ln.get("box_page_norm") or ln.get("box_page")
    try:
        idx = int(ln.get("index"))
    except (TypeError, ValueError):
        idx = 0
    if isinstance(box, (list, tuple)) and len(box) >= 4:
        try:
            x1, y1, x2, y2 = (float(box[0]), float(box[1]), float(box[2]), float(box[3]))
            return ((y1 + y2) / 2.0, (x1 + x2) / 2.0, idx)
        except (TypeError, ValueError):
            pass
    return (0.0, 0.0, idx)


def _ocr_text_compact(s: Any) -> str:
    t = re.sub(r"[\s\u3000]+", "", str(s or "").strip())
    for a, b in (("（", "("), ("）", ")"), ("【", "["), ("】", "]"), ("，", ","), ("：", ":")):
        t = t.replace(a, b)
    return t


def _ocr_line_xyxy_norm(ln: Dict[str, Any]) -> Optional[List[float]]:
    box = ln.get("box_page_norm") or ln.get("box_page")
    if not isinstance(box, (list, tuple)) or len(box) < 4:
        return None
    try:
        return [float(box[0]), float(box[1]), float(box[2]), float(box[3])]
    except (TypeError, ValueError):
        return None


def _cluster_ocr_rows(
    lines: Sequence[Dict[str, Any]],
    *,
    y_tol: Optional[float] = None,
) -> List[List[Dict[str, Any]]]:
    """按 y 聚成阅读行，行内按 x 从左到右排序。"""
    items: List[Tuple[float, float, float, Dict[str, Any]]] = []
    heights: List[float] = []
    for ln in lines:
        if not isinstance(ln, dict):
            continue
        bb = _ocr_line_xyxy_norm(ln)
        if not bb:
            continue
        cy = (bb[1] + bb[3]) / 2.0
        cx = (bb[0] + bb[2]) / 2.0
        h = abs(bb[3] - bb[1])
        heights.append(h)
        items.append((cy, cx, h, ln))
    if not items:
        return []
    items.sort(key=lambda t: (t[0], t[1]))
    med_h = sorted(heights)[len(heights) // 2] if heights else 12.0
    # 勿用过大下限，否则单字测试/密排行会被并成一行，导致「页+第」乱序拼接
    tol = float(y_tol) if y_tol is not None else max(med_h * 0.7, 1.0)
    rows: List[List[Tuple[float, float, Dict[str, Any]]]] = []
    for cy, cx, _h, ln in items:
        if not rows or abs(cy - rows[-1][0][0]) > tol:
            rows.append([(cy, cx, ln)])
        else:
            rows[-1].append((cy, cx, ln))
    out: List[List[Dict[str, Any]]] = []
    for row in rows:
        row.sort(key=lambda t: t[1])
        out.append([t[2] for t in row])
    return out


def _bbox_center(bb: Optional[List[float]]) -> Optional[Tuple[float, float]]:
    if not bb or len(bb) < 4:
        return None
    return ((bb[0] + bb[2]) / 2.0, (bb[1] + bb[3]) / 2.0)


def _point_in_band(cx: float, cy: float, band: List[float], *, pad: float = 4.0) -> bool:
    if len(band) < 4:
        return False
    return (band[0] - pad) <= cx <= (band[2] + pad) and (band[1] - pad) <= cy <= (band[3] + pad)


def _find_concat_ocr_indices_for_label(
    label: str,
    lines: Sequence[Dict[str, Any]],
    occupied: Optional[set] = None,
    *,
    max_label_chars: int = 8,
    prefer_bottom: bool = False,
) -> List[int]:
    """在未占用 OCR 中按「同行、从左到右」相邻拼字（制+图→制图；禁止页+第→第页）。"""
    target = _ocr_text_compact(label)
    if not target or len(target) > max_label_chars:
        return []
    occ = occupied if occupied is not None else set()
    free: List[Dict[str, Any]] = []
    for ln in lines:
        if not isinstance(ln, dict) or "index" not in ln:
            continue
        try:
            idx = int(ln["index"])
        except (TypeError, ValueError):
            continue
        if idx in occ:
            continue
        t = str(ln.get("text") or "").strip()
        if not t:
            continue
        free.append(ln)
    if not free:
        return []

    matches: List[Tuple[float, List[int]]] = []
    for row in _cluster_ocr_rows(free):
        texts = [_ocr_text_compact(ln.get("text")) for ln in row]
        idxs: List[int] = []
        cys: List[float] = []
        for ln in row:
            try:
                idxs.append(int(ln["index"]))
            except (TypeError, ValueError):
                idxs.append(-1)
            bb = _ocr_line_xyxy_norm(ln)
            cys.append(((bb[1] + bb[3]) / 2.0) if bb else 0.0)
        n = len(row)
        for win in range(min(len(target), n), 0, -1):
            for i in range(0, n - win + 1):
                if any(idxs[i + k] < 0 for k in range(win)):
                    continue
                if "".join(texts[i : i + win]) != target:
                    continue
                ids = [idxs[i + k] for k in range(win)]
                cy = sum(cys[i : i + win]) / win
                matches.append((cy, ids))
                break  # 本行同一窗口长度只取最左一处
            else:
                continue
            break  # 本行已命中（优先最长窗）

    if not matches:
        return []
    if prefer_bottom:
        return max(matches, key=lambda m: (m[0], m[1][0] if m[1] else 0))[1]
    return min(matches, key=lambda m: (m[0], m[1][0] if m[1] else 0))[1]


def _sheet_page_label_kind(label: Any) -> Optional[str]:
    """第页/共页（及第张/共张）→ di | gong。"""
    s = _ocr_text_compact(label)
    if s in ("第页", "第张"):
        return "di"
    if s in ("共页", "共张"):
        return "gong"
    return None


def _find_sheet_page_ocr_indices(
    kind: str,
    lines: Sequence[Dict[str, Any]],
    occupied: Optional[set] = None,
    *,
    prefer_bottom: bool = True,
) -> List[int]:
    """页次：整词，或同行「第/共」右侧紧邻「页/张」。"""
    occ = occupied if occupied is not None else set()
    head = "第" if kind == "di" else "共"
    tail_opts = ("页", "张")
    whole = head + "页" if kind == "di" else head + "页"
    whole_alts = (head + "页", head + "张")

    matches: List[Tuple[float, List[int]]] = []
    free = []
    for ln in lines:
        if not isinstance(ln, dict) or "index" not in ln:
            continue
        try:
            idx = int(ln["index"])
        except (TypeError, ValueError):
            continue
        if idx in occ:
            continue
        if str(ln.get("text") or "").strip():
            free.append(ln)

    for row in _cluster_ocr_rows(free):
        for i, ln in enumerate(row):
            try:
                idx = int(ln["index"])
            except (TypeError, ValueError):
                continue
            t = _ocr_text_compact(ln.get("text"))
            bb = _ocr_line_xyxy_norm(ln)
            cy = ((bb[1] + bb[3]) / 2.0) if bb else 0.0
            if t in whole_alts or (t.startswith(head) and any(t.endswith(x) for x in tail_opts) and len(t) <= 6):
                matches.append((cy, [idx]))
                continue
            if t != head:
                continue
            # 右侧找页/张（可夹空白页码，但评测台常见是第|页 相邻）
            for j in range(i + 1, min(i + 4, len(row))):
                tj = _ocr_text_compact(row[j].get("text"))
                if tj in tail_opts:
                    try:
                        jdx = int(row[j]["index"])
                    except (TypeError, ValueError):
                        break
                    matches.append((cy, [idx, jdx]))
                    break
                if tj and not tj.isdigit():
                    break

    if not matches:
        # 回退：同行左到右拼「第页」
        return _find_concat_ocr_indices_for_label(
            whole_alts[0], lines, occ, max_label_chars=4, prefer_bottom=prefer_bottom
        ) or _find_concat_ocr_indices_for_label(
            whole_alts[1], lines, occ, max_label_chars=4, prefer_bottom=prefer_bottom
        )
    if prefer_bottom:
        return max(matches, key=lambda m: (m[0], m[1][0] if m[1] else 0))[1]
    return min(matches, key=lambda m: (m[0], m[1][0] if m[1] else 0))[1]


def _boxes_from_ocr_indices(
    indices: Sequence[int],
    lines: Sequence[Dict[str, Any]],
    page_size: Dict[str, Any],
) -> Optional[List[float]]:
    by_idx = {}
    for ln in lines:
        if isinstance(ln, dict) and "index" in ln:
            try:
                by_idx[int(ln["index"])] = ln
            except (TypeError, ValueError):
                continue
    union: Optional[List[float]] = None
    for i in indices:
        ln = by_idx.get(int(i))
        if not ln:
            continue
        bb = _norm_box_to_page(ln.get("box_page_norm") or ln.get("box_page"), page_size)
        union = _merge_xyxy(union, bb)
    return union


def _ocr_line_cy(ln: Dict[str, Any]) -> float:
    return float(_ocr_line_reading_key(ln)[0])


def _pick_ocr_near_band(
    cands: Sequence[int],
    by_idx: Dict[int, Dict[str, Any]],
    band_cy: Optional[float],
) -> Optional[int]:
    """多命中时优先贴近已匹配表头带的 y；尚无带则取阅读序靠前（表头通常在变更区顶部）。"""
    free = [i for i in cands if i in by_idx]
    if not free:
        return None
    if band_cy is None:
        return min(free, key=lambda i: (_ocr_line_cy(by_idx[i]), i))
    return min(free, key=lambda i: (abs(_ocr_line_cy(by_idx[i]) - band_cy), i))


def _tighten_ids_to_y_band(
    matched_ids: Sequence[int],
    by_idx: Dict[int, Dict[str, Any]],
    *,
    max_span_norm: float = 25.0,
) -> List[int]:
    """丢掉偏离主表头带的 OCR（如变更表头「日期」误吃标题栏日期）。"""
    pts = [(i, _ocr_line_cy(by_idx[i])) for i in matched_ids if i in by_idx]
    if len(pts) <= 1:
        return list(matched_ids)
    # 取覆盖最多点、竖向跨度最小的中位邻域
    ys = sorted(y for _i, y in pts)
    best: List[int] = [pts[0][0]]
    best_span = 1e18
    for ci, cy in pts:
        near = [(i, y) for i, y in pts if abs(y - cy) <= max_span_norm]
        if not near:
            continue
        span = max(y for _i, y in near) - min(y for _i, y in near)
        if len(near) > len(best) or (len(near) == len(best) and span < best_span):
            best = [i for i, _y in near]
            best_span = span
    # 若仍过散，退回中位数邻域
    if len(best) >= max(1, (len(pts) + 1) // 2):
        return best
    mid = ys[len(ys) // 2]
    return [i for i, y in pts if abs(y - mid) <= max_span_norm] or [pts[len(pts) // 2][0]]


def _guess_revision_header_bands_from_ocr(
    lines: Sequence[Dict[str, Any]],
    page_size: Dict[str, Any],
) -> List[List[float]]:
    """pred.revisions 为空时，用 OCR 线索推断变更表头带，供标题栏排除误匹配。"""
    hint_subs = ("标记处数", "更改文件", "签字日期", "修改标记")
    hint_exact = {"标记", "处数", "更改文件号", "更改文件名", "年月日"}
    hint_bbs: List[List[float]] = []
    hint_cys: List[float] = []
    all_items: List[Tuple[float, List[float]]] = []
    for ln in lines:
        if not isinstance(ln, dict):
            continue
        t = _ocr_text_compact(ln.get("text"))
        bb = _norm_box_to_page(ln.get("box_page_norm") or ln.get("box_page"), page_size)
        if not bb:
            continue
        cy = (bb[1] + bb[3]) / 2.0
        all_items.append((cy, bb))
        if t in hint_exact or any(h in t for h in hint_subs):
            hint_bbs.append(bb)
            hint_cys.append(cy)
    if not hint_cys:
        return []
    # 主带：hint 的中位 y 邻域
    mid = sorted(hint_cys)[len(hint_cys) // 2]
    tol = 18.0
    band_bbs = [bb for cy, bb in all_items if abs(cy - mid) <= tol]
    # 至少要覆盖 hint
    band_bbs.extend(hint_bbs)
    union: Optional[List[float]] = None
    for bb in band_bbs:
        union = _merge_xyxy(union, bb)
    return [union] if union else []


def _revision_header_band_bbox(
    headers: Sequence[str],
    lines: Sequence[Dict[str, Any]],
    page_size: Dict[str, Any],
    parent_bbox: Optional[List[float]],
    crop_bb: Optional[List[float]],
) -> Optional[List[float]]:
    """变更表头：整词 + 粘连/拼接匹配 OCR，并成一条表头带框（不按列切开）。"""
    hs = [str(h).strip() for h in headers if str(h).strip()]
    if not hs:
        return parent_bbox or crop_bb
    occ: set = set()
    matched_ids: List[int] = []
    by_text: Dict[str, List[int]] = {}
    by_idx: Dict[int, Dict[str, Any]] = {}
    for ln in lines:
        if not isinstance(ln, dict) or "index" not in ln:
            continue
        try:
            idx = int(ln["index"])
        except (TypeError, ValueError):
            continue
        t = str(ln.get("text") or "").strip()
        by_idx[idx] = ln
        if t:
            by_text.setdefault(_ocr_text_compact(t), []).append(idx)
            by_text.setdefault(t, []).append(idx)

    def _band_cy() -> Optional[float]:
        if not matched_ids:
            return None
        ys = [_ocr_line_cy(by_idx[i]) for i in matched_ids if i in by_idx]
        return (sum(ys) / len(ys)) if ys else None

    unmatched = list(range(len(hs)))
    # 1) 整词（多命中贴已匹配带；忌一律取最靠下，会吃到标题栏「日期」）
    still = []
    for j in unmatched:
        key = _ocr_text_compact(hs[j])
        cands = [i for i in (by_text.get(key) or []) if i not in occ]
        if not cands:
            cands = [i for i in (by_text.get(hs[j]) or []) if i not in occ]
        pick = _pick_ocr_near_band(cands, by_idx, _band_cy())
        if pick is not None:
            occ.add(pick)
            matched_ids.append(pick)
        else:
            still.append(j)
    unmatched = still

    # 2) 连续未匹配 header 的拼接 == 某条未占用 OCR（父集），或未占用 OCR 相邻拼出 header 子串
    i = 0
    while i < len(unmatched):
        matched_run = False
        for win in range(len(unmatched) - i, 1, -1):
            js = unmatched[i : i + win]
            concat = _ocr_text_compact("".join(hs[j] for j in js))
            hit_ids = [k for k in (by_text.get(concat) or []) if k not in occ]
            if hit_ids:
                pick = _pick_ocr_near_band(hit_ids, by_idx, _band_cy())
                if pick is not None:
                    occ.add(pick)
                    matched_ids.append(pick)
                    i += win
                    matched_run = True
                    break
            found = _find_concat_ocr_indices_for_label(
                "".join(hs[j] for j in js), lines, occ, max_label_chars=24
            )
            if found:
                for k in found:
                    occ.add(k)
                    matched_ids.append(k)
                i += win
                matched_run = True
                break
        if not matched_run:
            j = unmatched[i]
            found = _find_concat_ocr_indices_for_label(hs[j], lines, occ, max_label_chars=8)
            if found:
                for k in found:
                    occ.add(k)
                    matched_ids.append(k)
            i += 1

    matched_ids = _tighten_ids_to_y_band(matched_ids, by_idx)
    union = _boxes_from_ocr_indices(matched_ids, lines, page_size)
    if union:
        return union
    return parent_bbox or crop_bb


def _bom_row_bbox_from_ocr(
    cells: Dict[str, Any],
    lines: Sequence[Dict[str, Any]],
    page_size: Dict[str, Any],
    hint_bbox: Optional[List[float]] = None,
) -> Optional[List[float]]:
    """明细行显示框：单元格就近 OCR 并集，并收紧到锚点同一行带（防跨多行）。"""
    pairs: List[Tuple[str, str]] = []
    for _k, v in cells.items():
        s = str(v).strip() if v is not None else ""
        if s:
            pairs.append((str(_k), s))
    if not pairs or not lines:
        return None

    by_idx: Dict[int, Dict[str, Any]] = {}
    by_text: Dict[str, List[Tuple[int, List[float]]]] = {}
    for i, ln in enumerate(lines):
        if not isinstance(ln, dict):
            continue
        t = str(ln.get("text") or "").strip()
        try:
            idx = int(ln["index"]) if "index" in ln else int(i)
        except (TypeError, ValueError):
            idx = int(i)
        bb = _norm_box_to_page(ln.get("box_page_norm") or ln.get("box_page"), page_size)
        if not bb:
            continue
        by_idx[idx] = ln
        if t:
            by_text.setdefault(t, []).append((idx, bb))
            by_text.setdefault(_ocr_text_compact(t), []).append((idx, bb))

    def _centers(bb: List[float]) -> Tuple[float, float]:
        return ((bb[0] + bb[2]) / 2.0, (bb[1] + bb[3]) / 2.0)

    def _n_hit(s: str) -> int:
        return len(by_text.get(s) or []) or 10**6

    pairs_sorted = sorted(pairs, key=lambda kv: (_n_hit(kv[1]), -len(kv[1])))
    anchor_s = pairs_sorted[0][1]
    cands = by_text.get(anchor_s) or by_text.get(_ocr_text_compact(anchor_s)) or []
    if not cands:
        return None

    hint_c = None
    if hint_bbox and len(hint_bbox) >= 4:
        hint_c = _centers([float(x) for x in hint_bbox[:4]])

    # 锚点：贴 hint 中心，否则取偏下（明细常自下而上）
    if hint_c:
        ax0, ay0 = hint_c
        anchor_idx, anchor_bb = min(
            cands,
            key=lambda it: (_centers(it[1])[0] - ax0) ** 2 + (_centers(it[1])[1] - ay0) ** 2,
        )
    else:
        anchor_idx, anchor_bb = max(cands, key=lambda it: _centers(it[1])[1])
    ax, ay = _centers(anchor_bb)
    picked_bb: List[List[float]] = [anchor_bb]
    used = {anchor_idx}

    for _k, s in pairs:
        opts = [it for it in (by_text.get(s) or by_text.get(_ocr_text_compact(s)) or []) if it[0] not in used]
        if not opts:
            continue
        best = min(opts, key=lambda it: (_centers(it[1])[0] - ax) ** 2 + (_centers(it[1])[1] - ay) ** 2)
        picked_bb.append(best[1])
        used.add(best[0])

    # 只保留与锚点同一行带的格子（丢掉飘到邻行的同文案，如数量「1」）
    anchor_h = abs(anchor_bb[3] - anchor_bb[1]) or 14.0
    y_tol = max(anchor_h * 0.85, 10.0)
    tight = [bb for bb in picked_bb if abs(_centers(bb)[1] - ay) <= y_tol]
    if not tight:
        tight = [anchor_bb]
    union: Optional[List[float]] = None
    for bb in tight:
        union = _merge_xyxy(union, bb)
    return union


def _field_item_bbox(
    f: Dict[str, Any],
    page_size: Dict[str, Any],
    crop_bbox: Dict[str, List[float]],
    *,
    ocr_data: Optional[Dict[str, Any]] = None,
    area_key: Optional[str] = None,
    exclude_bands: Optional[Sequence[List[float]]] = None,
) -> Optional[List[float]]:
    """字段-值关联框：优先 box_page；否则合并 label/value/norm；再 OCR 文本补；再回退 crop。

    明细/变更表行：优先使用落盘 ``box_page_norm``（管线已按 OCR 精炼）；
    仅当无行框时才按单元格文案就近匹配 OCR 并框。
    标题栏：同名 OCR 偏下；拼字须同行左→右；可排除变更表头带。
    """
    if f.get("box_page") and len(f.get("box_page") or []) >= 4:
        return [float(x) for x in f["box_page"][:4]]
    label_bb = _norm_box_to_page(f.get("box_label") or f.get("label_box_page_norm"), page_size)
    value_bb = _norm_box_to_page(f.get("box_value") or f.get("value_box_page_norm"), page_size)
    merged = _merge_xyxy(label_bb, value_bb)
    if merged:
        return merged
    base = None
    if f.get("box_page_norm") and len(f.get("box_page_norm") or []) >= 4:
        base = _norm_box_to_page(f["box_page_norm"], page_size)
    crop = str(f.get("_source_crop") or "")
    lines = ((ocr_data.get(crop) or {}).get("lines") or []) if ocr_data and crop else []
    prefer_bottom = area_key == "title_block"
    bands = [b for b in (exclude_bands or []) if isinstance(b, (list, tuple)) and len(b) >= 4]

    def _centers(bb: Optional[List[float]]) -> Optional[Tuple[float, float]]:
        return _bbox_center(bb)

    def _excluded(bb: Optional[List[float]]) -> bool:
        c = _centers(bb)
        if not c or not bands:
            return False
        return any(_point_in_band(c[0], c[1], list(b)) for b in bands)

    def _nearest_line_box(text: str, anchor: Optional[List[float]]) -> Optional[List[float]]:
        s = str(text or "").strip()
        if not s:
            return None
        hits: List[List[float]] = []
        for ln in lines:
            if not isinstance(ln, dict):
                continue
            if str(ln.get("text") or "").strip() != s:
                if _ocr_text_compact(ln.get("text")) != _ocr_text_compact(s):
                    continue
            bb = _norm_box_to_page(ln.get("box_page_norm") or ln.get("box_page"), page_size)
            if bb and not _excluded(bb):
                hits.append(bb)
        if not hits:
            return None
        if len(hits) == 1:
            return hits[0]
        ac = _centers(anchor)
        if ac:
            ax, ay = ac

            def _d(bb: List[float]) -> float:
                c = _centers(bb)
                assert c is not None
                return (c[0] - ax) ** 2 + (c[1] - ay) ** 2

            return min(hits, key=_d)
        if prefer_bottom:
            return max(hits, key=lambda bb: (bb[1] + bb[3]) / 2.0)
        return max(hits, key=lambda bb: (bb[1] + bb[3]) / 2.0)

    # 明细/变更行：优先用 OCR 单元格就近并收紧到单行带；落盘 box 仅作锚点提示，
    # 避免管线 box_page_norm 跨多行时左侧点选罩住邻行。
    cells = _table_row_cells(f)
    is_table_row = bool(cells) and "label" not in f and "value" not in f
    if ocr_data and crop and is_table_row:
        refined = _bom_row_bbox_from_ocr(cells, lines, page_size, hint_bbox=base)
        if refined:
            return refined
    if is_table_row and base:
        return base
    if ocr_data and crop and is_table_row:
        scored: List[Tuple[int, int, str]] = []
        for _k, v in cells.items():
            s = str(v).strip() if v is not None else ""
            if not s:
                continue
            n_hit = sum(1 for ln in lines if str(ln.get("text") or "").strip() == s)
            scored.append((n_hit if n_hit else 10**6, -len(s), s))
        scored.sort()
        union: Optional[List[float]] = None
        if scored:
            anchor = _nearest_line_box(scored[0][2], None)
            union = anchor
            for _nh, _nl, s in scored:
                hit = _nearest_line_box(s, union or anchor)
                if hit:
                    union = _merge_xyxy(union, hit)
        if union:
            return union

    # 标题栏/附加栏：用 OCR 文本再并为 label+value 外接框；短 label 允许未占用行相邻拼字
    if ocr_data and crop and ("label" in f or "value" in f):
        occ = f.get("_ocr_occupied") if isinstance(f.get("_ocr_occupied"), set) else None

        def _claim_label_candidates(text: str) -> List[Tuple[float, List[int], List[float]]]:
            """返回 (cy, indices, union_bb) 候选；含整词与同行拼字。"""
            s = str(text or "").strip()
            if not s:
                return []
            out: List[Tuple[float, List[int], List[float]]] = []
            # 整词
            for ln in lines:
                if not isinstance(ln, dict):
                    continue
                raw = str(ln.get("text") or "").strip()
                if raw != s and _ocr_text_compact(raw) != _ocr_text_compact(s):
                    continue
                try:
                    ii = int(ln["index"])
                except (TypeError, ValueError, KeyError):
                    continue
                if occ is not None and ii in occ:
                    continue
                bb = _norm_box_to_page(ln.get("box_page_norm") or ln.get("box_page"), page_size)
                if not bb or _excluded(bb):
                    continue
                cy = (bb[1] + bb[3]) / 2.0
                out.append((cy, [ii], bb))
            # 拼字（整词之外再找；标题栏与明细都可能一边整词一边拆字）
            concat_ids = _find_concat_ocr_indices_for_label(
                s, lines, occ, prefer_bottom=prefer_bottom
            )
            if concat_ids:
                # 若拼字结果已被整词覆盖则跳过
                if not any(set(concat_ids) == set(ids) for _cy, ids, _bb in out):
                    bb = _boxes_from_ocr_indices(concat_ids, lines, page_size)
                    if bb and not _excluded(bb):
                        cy = (bb[1] + bb[3]) / 2.0
                        out.append((cy, list(concat_ids), bb))
            return out

        def _pick_candidate(
            cands: List[Tuple[float, List[int], List[float]]],
            anchor: Optional[List[float]],
        ) -> Optional[Tuple[List[int], List[float]]]:
            if not cands:
                return None
            ac = _centers(anchor)
            if ac and not prefer_bottom:
                ax, ay = ac

                def _d(item: Tuple[float, List[int], List[float]]) -> float:
                    c = _centers(item[2])
                    assert c is not None
                    return (c[0] - ax) ** 2 + (c[1] - ay) ** 2

                pick = min(cands, key=_d)
            elif prefer_bottom:
                # 标题栏：偏下；有 value 锚点时在最靠下的一批里贴锚点
                if ac:
                    ax, ay = ac
                    max_cy = max(it[0] for it in cands)
                    near_bottom = [it for it in cands if it[0] >= max_cy - 20.0]
                    pick = min(
                        near_bottom,
                        key=lambda it: (
                            ((_centers(it[2]) or (0.0, 0.0))[0] - ax) ** 2
                            + ((_centers(it[2]) or (0.0, 0.0))[1] - ay) ** 2
                        ),
                    )
                else:
                    pick = max(cands, key=lambda it: (it[0], it[1][0] if it[1] else 0))
            else:
                pick = min(cands, key=lambda it: (it[0], it[1][0] if it[1] else 0))
            return pick[1], pick[2]

        def _claim_exact(text: str, anchor: Optional[List[float]]) -> Optional[List[float]]:
            s = str(text or "").strip()
            if not s:
                return None
            hits_idx: List[int] = []
            hits_bb: List[List[float]] = []
            for ln in lines:
                if not isinstance(ln, dict):
                    continue
                raw = str(ln.get("text") or "").strip()
                if raw != s and _ocr_text_compact(raw) != _ocr_text_compact(s):
                    continue
                try:
                    ii = int(ln["index"])
                except (TypeError, ValueError, KeyError):
                    continue
                if occ is not None and ii in occ:
                    continue
                bb = _norm_box_to_page(ln.get("box_page_norm") or ln.get("box_page"), page_size)
                if bb and not _excluded(bb):
                    hits_idx.append(ii)
                    hits_bb.append(bb)
            if not hits_bb:
                return None
            if len(hits_bb) == 1:
                pick_i, pick_bb = 0, hits_bb[0]
            else:
                ac = _centers(anchor)
                if ac and not prefer_bottom:
                    ax, ay = ac

                    def _d(k: int) -> float:
                        c = _centers(hits_bb[k])
                        assert c is not None
                        return (c[0] - ax) ** 2 + (c[1] - ay) ** 2

                    pick_i = min(range(len(hits_bb)), key=_d)
                elif prefer_bottom:
                    pick_i = max(
                        range(len(hits_bb)),
                        key=lambda k: (hits_bb[k][1] + hits_bb[k][3]) / 2.0,
                    )
                else:
                    pick_i = min(
                        range(len(hits_bb)),
                        key=lambda k: (hits_bb[k][1] + hits_bb[k][3]) / 2.0,
                    )
                pick_bb = hits_bb[pick_i]
            if occ is not None:
                occ.add(hits_idx[pick_i])
            return pick_bb

        value_s = str(f.get("value") or "").strip()
        value_bb2 = _claim_exact(value_s, base) if value_s else None
        label_s = str(f.get("label") or "").strip()
        label_bb2: Optional[List[float]] = None
        sheet_kind = _sheet_page_label_kind(label_s)
        if sheet_kind:
            ids = _find_sheet_page_ocr_indices(
                sheet_kind, lines, occ, prefer_bottom=prefer_bottom or True
            )
            if ids:
                # 过滤变更带
                bb = _boxes_from_ocr_indices(ids, lines, page_size)
                if bb and not _excluded(bb):
                    label_bb2 = bb
                    if occ is not None:
                        occ.update(ids)
        elif label_s:
            label_anchor = value_bb2 if value_bb2 else (base if value_s else None)
            # 标题栏：整词+拼字候选里偏下（明细整词在上、标题拆字在下也能选对）
            if prefer_bottom or area_key == "title_block":
                cands = _claim_label_candidates(label_s)
                picked = _pick_candidate(cands, label_anchor)
                if picked:
                    ids, label_bb2 = picked
                    if occ is not None:
                        occ.update(ids)
            else:
                # 附加栏：空值按阅读序自上而下；有值贴锚点
                label_bb2 = _claim_exact(label_s, label_anchor)
                if not label_bb2:
                    concat_ids = _find_concat_ocr_indices_for_label(
                        label_s, lines, occ, prefer_bottom=False
                    )
                    if concat_ids:
                        label_bb2 = _boxes_from_ocr_indices(concat_ids, lines, page_size)
                        if occ is not None:
                            occ.update(concat_ids)
        claimed = _merge_xyxy(label_bb2, value_bb2)
        if claimed:
            return claimed
        if base and not _excluded(base):
            return base
    if base:
        return base
    if crop and crop in crop_bbox:
        return crop_bbox[crop]
    return None


_FIELD_ROW_META_KEYS = frozenset(
    {
        "_source_crop",
        "_header_only",
        "_explicit_empty",
        "_headers",
        "is_header_inferred",
        "box_page",
        "box_page_norm",
        "box_crop",
        "box",
        "box_label",
        "box_value",
        "label_box_page_norm",
        "value_box_page_norm",
        "ocr_line_indices",
        "confidence",
        "score",
    }
)


def _table_row_cells(f: Dict[str, Any]) -> Dict[str, Any]:
    """从 bom/revisions 行对象抽出表头→单元格（跳过坐标/元数据键）。"""
    cells: Dict[str, Any] = {}
    for k, v in f.items():
        if k in _FIELD_ROW_META_KEYS or str(k).startswith("_"):
            continue
        cells[str(k)] = "" if v is None else v
    return cells


_PRED_TEXT_AREA_KEYS = (
    "title_block",
    "additional_block",
    "bom",
    "revisions",
    "technical_requirements",
)


def _slice_pred_text_areas(raw: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """只保留 GT-E 业务区块，丢掉 merged 里的 sources / _bom_canonical_headers 等元数据。"""
    if not isinstance(raw, dict):
        return None
    out: Dict[str, Any] = {}
    for key in _PRED_TEXT_AREA_KEYS:
        if key not in raw:
            continue
        val = raw.get(key)
        if val is None:
            out[key] = [] if key != "technical_requirements" else None
        else:
            out[key] = val
    return out if out else None


def _resolve_pred_text_areas(
    unified: Optional[Dict[str, Any]],
    pred_fields: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """GT-E 推理文本区：优先 text_fields/merged，再回退 unified.text_areas。

    网关曾漏传 additional_block 时，unified 可能缺附加栏，而 merged 仍完整。
    直接读 merged 时须剔除 sources / _bom_* 等非区块字段，避免侧栏出现莫名芯片。
    """
    keys = _PRED_TEXT_AREA_KEYS
    if isinstance(pred_fields, dict):
        if isinstance(pred_fields.get("text_areas"), dict):
            sliced = _slice_pred_text_areas(pred_fields["text_areas"])
            if sliced:
                return sliced
        if any(k in pred_fields for k in keys):
            sliced = _slice_pred_text_areas(pred_fields)
            if sliced:
                return sliced
    if isinstance(unified, dict) and isinstance(unified.get("text_areas"), dict):
        return _slice_pred_text_areas(unified["text_areas"]) or unified["text_areas"]
    return None


def _header_cell_rows(
    *,
    area_key: str,
    area_label: str,
    row_index: int,
    f: Dict[str, Any],
    headers: List[str],
    page_size: Dict[str, Any],
    crop_bbox: Dict[str, List[float]],
    ocr_data: Optional[Dict[str, Any]],
    parent_bbox: Optional[List[float]],
) -> List[Dict[str, Any]]:
    """仅表头行 → 每列表头一个可定位行（优先 ocr_line_indices / OCR 文案匹配）。"""
    crop = str(f.get("_source_crop") or "")
    lines = ((ocr_data.get(crop) or {}).get("lines") or []) if ocr_data and crop else []
    idxs = f.get("ocr_line_indices") if isinstance(f.get("ocr_line_indices"), list) else []

    def _line_bbox(ln: Dict[str, Any]) -> Optional[List[float]]:
        return _norm_box_to_page(ln.get("box_page_norm") or ln.get("box_page"), page_size)

    cell_bboxes: List[Optional[List[float]]] = []
    # 索引与表头一一对应时优先用索引（与抽字段落盘一致）
    if idxs and len(idxs) == len(headers) and lines:
        for ix in idxs:
            try:
                ii = int(ix)
            except (TypeError, ValueError):
                cell_bboxes.append(None)
                continue
            if 0 <= ii < len(lines) and isinstance(lines[ii], dict):
                cell_bboxes.append(_line_bbox(lines[ii]))
            else:
                cell_bboxes.append(None)
    else:
        for h in headers:
            hit: Optional[List[float]] = None
            hs = str(h or "").strip()
            if hs and lines:
                for ln in lines:
                    if not isinstance(ln, dict):
                        continue
                    if str(ln.get("text") or "").strip() != hs:
                        continue
                    hit = _line_bbox(ln)
                    if hit:
                        break
            cell_bboxes.append(hit)

    rows: List[Dict[str, Any]] = []
    for j, h in enumerate(headers):
        bb = cell_bboxes[j] if j < len(cell_bboxes) else None
        if not bb:
            bb = parent_bbox
        if not bb and crop and crop in crop_bbox:
            bb = crop_bbox[crop]
        rows.append(
            {
                "id": f"fld_{area_key}_{row_index}_hdr_{j}",
                "area": area_key,
                "area_label": area_label,
                "field_label": h,
                "field_value": None,
                "text": h,
                "display": "table_header_cell",
                "bbox": bb,
                "source_crop": f.get("_source_crop"),
                "kind": "table_header_cell",
                "header_only": True,
                "header_index": j,
                "headers": list(headers),
            }
        )
    return rows


def _text_field_rows(
    text_areas: Optional[Dict[str, Any]], coord_meta: Optional[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """GT-E 文本区字段结构化行。

    - 标题栏 / 附加栏：键值对（label/value）
    - 明细/变更：表格行（每元素一行，列名为 key）
    - 变更/明细仅表头：拆成每列表头单元格行，便于展示与坐标联动
    - 技术要求：字符串列表（text），非键值对
    """
    area_labels = {
        "title_block": "标题栏",
        "additional_block": "附加栏",
        "bom": "明细表",
        "revisions": "变更区",
        "technical_requirements": "技术要求",
    }
    page_size = (coord_meta or {}).get("page_size") or {}
    if isinstance(page_size, (list, tuple)) and len(page_size) >= 2:
        page_size = {"width": float(page_size[0]), "height": float(page_size[1])}
    elif not isinstance(page_size, dict):
        page_size = {}
    crop_bbox = _crop_bbox_map(coord_meta)
    ocr_data = (coord_meta or {}).get("ocr_data") if isinstance(coord_meta, dict) else None
    rows: List[Dict[str, Any]] = []
    ocr_occupied_by_crop: Dict[str, set] = {}
    # 标题栏匹配时排除同 crop 变更表头带（避免「日期」吃到变更列表头）
    rev_exclude_bands: Dict[str, List[List[float]]] = {}
    if isinstance(ocr_data, dict):
        for rf in (text_areas or {}).get("revisions") or []:
            if not isinstance(rf, dict) or not bool(rf.get("_header_only")):
                continue
            cid = str(rf.get("_source_crop") or "")
            headers = rf.get("_headers") if isinstance(rf.get("_headers"), list) else []
            if not headers:
                headers = [
                    str(k)
                    for k in rf.keys()
                    if str(k) not in _FIELD_ROW_META_KEYS and not str(k).startswith("_")
                ]
            headers = [str(h) for h in headers if str(h).strip()]
            if not cid or not headers:
                continue
            lines = ((ocr_data.get(cid) or {}).get("lines") or [])
            band = _revision_header_band_bbox(
                headers,
                lines if isinstance(lines, list) else [],
                page_size if isinstance(page_size, dict) else {},
                None,
                crop_bbox.get(cid),
            )
            if band:
                rev_exclude_bands.setdefault(cid, []).append(band)
        # revisions 漏抽时仍按 OCR 线索挡一层
        title_crops = {
            str(f.get("_source_crop") or "")
            for f in ((text_areas or {}).get("title_block") or [])
            if isinstance(f, dict) and f.get("_source_crop")
        }
        for cid in title_crops:
            if cid in rev_exclude_bands:
                continue
            lines = ((ocr_data.get(cid) or {}).get("lines") or [])
            for band in _guess_revision_header_bands_from_ocr(
                lines if isinstance(lines, list) else [],
                page_size if isinstance(page_size, dict) else {},
            ):
                rev_exclude_bands.setdefault(cid, []).append(band)
    for area_key, fields in (text_areas or {}).items():
        if area_key not in area_labels:
            continue
        if not isinstance(fields, list):
            continue
        is_tech = area_key == "technical_requirements"
        is_table = area_key in ("bom", "revisions")
        for i, f in enumerate(fields):
            if isinstance(f, str):
                f = {"text": f}
            if not isinstance(f, dict):
                continue
            text = f.get("text")
            label = f.get("label")
            value = f.get("value")
            crop_id = str(f.get("_source_crop") or "")
            f_bind = f
            if area_key in ("title_block", "additional_block") and crop_id:
                # 同 crop 内顺序占用 OCR，供短 label 拼字避开已用行
                f_bind = dict(f)
                f_bind["_ocr_occupied"] = ocr_occupied_by_crop.setdefault(crop_id, set())
            exclude = rev_exclude_bands.get(crop_id) if area_key == "title_block" else None
            bbox = _field_item_bbox(
                f_bind,
                page_size if isinstance(page_size, dict) else {},
                crop_bbox,
                ocr_data=ocr_data if isinstance(ocr_data, dict) else None,
                area_key=area_key,
                exclude_bands=exclude,
            )
            if is_tech:
                content = text if text is not None else (value if value is not None else label)
                rows.append(
                    {
                        "id": f"fld_{area_key}_{i}",
                        "area": area_key,
                        "area_label": area_labels.get(area_key, area_key),
                        "field_label": None,
                        "field_value": None,
                        "text": content,
                        "display": "string",
                        "bbox": bbox,
                        "source_crop": f.get("_source_crop"),
                        "kind": "tech_line",
                    }
                )
            elif is_table:
                if bool(f.get("_explicit_empty")):
                    continue
                # 变更栏仅表头：一行汇总 + 一条表头带框（不按列拆点）
                if bool(f.get("_header_only")) and area_key == "revisions":
                    headers = f.get("_headers") if isinstance(f.get("_headers"), list) else []
                    if not headers:
                        headers = [
                            str(k)
                            for k in f.keys()
                            if str(k) not in _FIELD_ROW_META_KEYS and not str(k).startswith("_")
                        ]
                    headers = [str(h) for h in headers if str(h).strip()]
                    lines = (
                        ((ocr_data or {}).get(crop_id) or {}).get("lines") or []
                        if isinstance(ocr_data, dict) and crop_id
                        else []
                    )
                    band = _revision_header_band_bbox(
                        headers,
                        lines if isinstance(lines, list) else [],
                        page_size if isinstance(page_size, dict) else {},
                        bbox,
                        crop_bbox.get(crop_id) if crop_id else None,
                    )
                    rows.append(
                        {
                            "id": f"fld_{area_key}_{i}_hdr_band",
                            "area": area_key,
                            "area_label": area_labels.get(area_key, area_key),
                            "field_label": "表头",
                            "field_value": " | ".join(headers) if headers else None,
                            "text": " | ".join(headers) if headers else "（仅表头）",
                            "cells": {},
                            "headers": list(headers),
                            "display": "table_header_band",
                            "bbox": band,
                            "source_crop": f.get("_source_crop"),
                            "kind": "table_header_band",
                            "header_only": True,
                        }
                    )
                    continue
                # 明细仅表头：仍按列拆（少见）；变更已走 band
                if bool(f.get("_header_only")):
                    headers = f.get("_headers") if isinstance(f.get("_headers"), list) else []
                    if not headers:
                        headers = [
                            str(k)
                            for k in f.keys()
                            if str(k) not in _FIELD_ROW_META_KEYS and not str(k).startswith("_")
                        ]
                    headers = [str(h) for h in headers if str(h).strip()]
                    if headers:
                        rows.extend(
                            _header_cell_rows(
                                area_key=area_key,
                                area_label=area_labels.get(area_key, area_key),
                                row_index=i,
                                f=f,
                                headers=headers,
                                page_size=page_size if isinstance(page_size, dict) else {},
                                crop_bbox=crop_bbox,
                                ocr_data=ocr_data if isinstance(ocr_data, dict) else None,
                                parent_bbox=bbox,
                            )
                        )
                    else:
                        rows.append(
                            {
                                "id": f"fld_{area_key}_{i}",
                                "area": area_key,
                                "area_label": area_labels.get(area_key, area_key),
                                "field_label": None,
                                "field_value": None,
                                "text": None,
                                "cells": {},
                                "headers": [],
                                "display": "table_row",
                                "bbox": bbox,
                                "source_crop": f.get("_source_crop"),
                                "kind": "table_row",
                                "header_only": True,
                            }
                        )
                    continue
                cells = _table_row_cells(f)
                # 兼容误写成 label/value 的表行
                if not cells and (label is not None or value is not None):
                    cells = {"字段": label or "", "值": value if value is not None else ""}
                # 明细数据行：x 一律扩到所属 table crop 左右边
                row_bb = bbox
                if area_key == "bom" and crop_id and crop_id in crop_bbox:
                    row_bb = _expand_bbox_x_to_crop(bbox, crop_bbox.get(crop_id))
                rows.append(
                    {
                        "id": f"fld_{area_key}_{i}",
                        "area": area_key,
                        "area_label": area_labels.get(area_key, area_key),
                        "field_label": None,
                        "field_value": None,
                        "text": None,
                        "cells": cells,
                        "display": "table_row",
                        "bbox": row_bb,
                        "source_crop": f.get("_source_crop"),
                        "kind": "table_row",
                        "header_only": False,
                    }
                )
            else:
                rows.append(
                    {
                        "id": f"fld_{area_key}_{i}",
                        "area": area_key,
                        "area_label": area_labels.get(area_key, area_key),
                        "field_label": label,
                        "field_value": value,
                        "text": text,
                        "display": "kv",
                        "bbox": bbox,
                        "source_crop": f.get("_source_crop"),
                        "kind": "text_field",
                    }
                )
    return rows


def _annotation_source(ann: Dict[str, Any]) -> str:
    """OCR | YOLO，与 :8080 图纸解析页同源规则。"""
    if resolve_annotation_display_source is not None:
        return resolve_annotation_display_source(
            row_src=str(ann.get("source") or ""),
            attribute_ids=list(ann.get("attribute_ids") or []),
            class_name=str(ann.get("class_name") or ""),
            crop_path=str(ann.get("crop_path") or ""),
        )
    return str(ann.get("source") or "YOLO").strip().upper() or "YOLO"


def _annotation_label_zh(ann: Dict[str, Any]) -> str:
    zh = str(ann.get("attributes_zh") or "").strip()
    if zh:
        return zh.split(";")[0].strip() or zh
    for aid in ann.get("attribute_ids") or []:
        key = str(aid or "").strip()
        if key and key in _ATTR_LABEL_ZH:
            return _ATTR_LABEL_ZH[key]
    cls = str(ann.get("class_name") or "").strip().lower()
    if cls in ANNOTATION_CLASS_LABELS:
        return str(ANNOTATION_CLASS_LABELS[cls])
    if cls in _ATTR_LABEL_ZH:
        return _ATTR_LABEL_ZH[cls]
    return cls or "标注"


def _annotation_rows(
    annotations: Optional[List[Any]],
    *,
    with_vlm: bool = False,
    source_filter: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """标注行；source_filter=OCR|YOLO 时按 8080 同源规则过滤。"""
    want = (source_filter or "").strip().upper() or None
    rows: List[Dict[str, Any]] = []
    for ann in annotations or []:
        if not isinstance(ann, dict):
            continue
        bbox = ann.get("bbox") or ann.get("box_page")
        if not bbox or len(bbox) < 4:
            continue
        src = _annotation_source(ann)
        if want and src != want:
            continue
        label_zh = _annotation_label_zh(ann)
        row = {
            "id": str(ann.get("annotation_id") or ""),
            "label": label_zh,
            "label_zh": label_zh,
            "class_name": ann.get("class_name"),
            "attribute_ids": list(ann.get("attribute_ids") or []),
            "attributes_zh": ann.get("attributes_zh") or "",
            "source": src,
            "content": ann.get("content"),
            "text": ann.get("content"),
            "bbox": [float(x) for x in bbox[:4]],
            "confidence": ann.get("confidence"),
            "score": ann.get("confidence"),
            "kind": "annotation",
        }
        if with_vlm:
            row["vlm_json"] = ann.get("vlm_json")
            row["vlm_summary"] = ann.get("vlm_summary")
        rows.append(row)
    return rows


def _bbox_iou(a: Any, b: Any) -> float:
    if not a or not b or len(a) < 4 or len(b) < 4:
        return 0.0
    ax1, ay1, ax2, ay2 = (float(x) for x in a[:4])
    bx1, by1, bx2, by2 = (float(x) for x in b[:4])
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def _norm_layout_class(raw: Any) -> str:
    """版面粗类归一：table/note/drawing/3d_project 等。"""
    s = str(raw or "").strip().lower()
    if not s:
        return ""
    aliases = {
        "table": "table",
        "表格": "table",
        "note": "note",
        "注记": "note",
        "drawing": "drawing",
        "绘图区": "drawing",
        "绘图": "drawing",
        "3d_project": "3d_project",
        "3d": "3d_project",
        "三维": "3d_project",
    }
    if s in aliases:
        return aliases[s]
    # 中文原样再试
    zh = str(raw or "").strip()
    return aliases.get(zh, s)


def _score_layout_detection(
    gt_rows: Sequence[Dict[str, Any]],
    pred_rows: Sequence[Dict[str, Any]],
    *,
    iou_thresh: float = 0.5,
) -> Dict[str, Any]:
    """版面检测（GT-A 框 ↔ 推理检测框）IoU 匹配。

    与语义标签确认（GT-T）不是同一套真值：这里只评「框有没有框对」，不评标题栏/明细栏等细标签。
    调用方须保证 gt/pred 已在同一像素坐标系。
    """
    gts = [
        r
        for r in (gt_rows or [])
        if isinstance(r, dict)
        and r.get("bbox")
        and _norm_layout_class(r.get("label") or r.get("region_type"))
    ]
    preds = [r for r in (pred_rows or []) if isinstance(r, dict) and r.get("bbox")]
    if not gts:
        return {"has_gt": False, "in_denom": False, "exclude_reason": "no_gt_a"}

    pairs: List[Tuple[float, int, int]] = []
    for gi, g in enumerate(gts):
        gc = _norm_layout_class(g.get("label") or g.get("region_type"))
        for pi, p in enumerate(preds):
            pc = _norm_layout_class(p.get("class_name") or p.get("label") or p.get("region_type"))
            if gc and pc and gc != pc:
                continue
            iou = _bbox_iou(g.get("bbox"), p.get("bbox"))
            if iou >= iou_thresh:
                pairs.append((iou, gi, pi))
    pairs.sort(reverse=True, key=lambda x: x[0])
    used_g: set = set()
    used_p: set = set()
    tp = fp = fn = 0
    table_tp = table_fn = 0
    for _, gi, pi in pairs:
        if gi in used_g or pi in used_p:
            continue
        used_g.add(gi)
        used_p.add(pi)
        tp += 1
        if _norm_layout_class(gts[gi].get("label") or gts[gi].get("region_type")) == "table":
            table_tp += 1
    for gi, g in enumerate(gts):
        if gi in used_g:
            continue
        fn += 1
        if _norm_layout_class(g.get("label") or g.get("region_type")) == "table":
            table_fn += 1
    for pi, _p in enumerate(preds):
        if pi in used_p:
            continue
        fp += 1

    table_gt_n = table_tp + table_fn
    precision = (tp / (tp + fp)) if (tp + fp) else None
    recall = (tp / (tp + fn)) if (tp + fn) else None
    table_miss = (table_fn / table_gt_n) if table_gt_n else None
    table_recall = (table_tp / table_gt_n) if table_gt_n else None
    return {
        "has_gt": True,
        "in_denom": True,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": precision,
        "recall": recall,
        "table_gt_n": table_gt_n,
        "table_tp": table_tp,
        "table_fn": table_fn,
        "table_miss_rate": table_miss,
        "table_recall": table_recall,
        "gt_n": len(gts),
        "pred_n": len(preds),
        "iou_thresh": iou_thresh,
    }


def _match_gt_instance(
    instances: Sequence[Dict[str, Any]],
    *,
    annotation_id: str = "",
    bbox: Optional[List[float]] = None,
    iou_thresh: float = 0.5,
) -> Optional[Dict[str, Any]]:
    """跨 run 对齐：优先 annotation_id，其次 bbox IoU。"""
    aid = str(annotation_id or "").strip()
    if aid:
        for inst in instances:
            if str(inst.get("annotation_id") or "").strip() == aid:
                return inst
    if not bbox:
        return None
    best: Optional[Dict[str, Any]] = None
    best_iou = iou_thresh
    for inst in instances:
        iou = _bbox_iou(bbox, inst.get("bbox"))
        if iou >= best_iou:
            best = inst
            best_iou = iou
    return best


def _rows_to_overlay(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for r in rows:
        bb = r.get("bbox")
        if not bb or len(bb) < 4:
            continue
        items.append(
            {
                "id": r.get("id"),
                "label": r.get("label") or r.get("field_label") or r.get("text") or r.get("id"),
                "bbox": bb,
                "kind": r.get("kind") or "item",
            }
        )
    return items


def _parse_drawing_phase_timings(log_text: str, drawing_id: str) -> Dict[str, Optional[float]]:
    """从 run.log 解析单张图分轨耗时（秒）。

    仅统计本图 gateway job_id 的进度行，避免多图并发时串台（否则会出现「等待」也显示别的图的秒数）。
    跳过(skipped) / 复用首帧已 done 不计时。
    """
    empty: Dict[str, Optional[float]] = {
        "parse_text_sec": None,
        "parse_ann_sec": None,
        "audit_text_sec": None,
        "audit_ann_sec": None,
        "parse_sec": None,
        "audit_sec": None,
        "queue_wait_sec": None,
        "active_sec": None,
        "total_sec": None,
    }
    lines = [ln.strip() for ln in (log_text or "").splitlines() if ln.strip()]
    if not lines or not drawing_id:
        return empty

    def _to_sec(ts: str) -> float:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()

    job_ids: set = set()
    in_scope = False
    scoped: List[str] = []
    did_re = re.escape(drawing_id)
    for ln in lines:
        if f"已入队 {drawing_id}" in ln:
            in_scope = True
            m_jobs = re.search(r"jobs=\[([^\]]*)\]", ln)
            if m_jobs:
                for part in m_jobs.group(1).split(","):
                    jid = part.strip().strip("'\"")
                    if jid:
                        job_ids.add(jid)
        m_wait = re.search(rf"等待 gateway job=(\S+)\s+\({did_re}\)", ln)
        if m_wait:
            in_scope = True
            job_ids.add(m_wait.group(1))
        if f"开始 {drawing_id}" in ln:
            in_scope = True
        if not in_scope:
            continue
        scoped.append(ln)
        if f"完成 {drawing_id}" in ln or f"失败 {drawing_id}" in ln or f"入队失败 {drawing_id}" in ln:
            break
    if not scoped:
        return empty

    track_keys = ("parse_text", "parse_ann", "audit_text", "audit_ann")
    started: Dict[str, float] = {}
    finished: Dict[str, float] = {}
    skipped: set = set()
    seen_status: Dict[str, str] = {}
    t0 = None
    t_done = None
    parse_end = None
    audit_start = None
    seen_parsing = False

    prog_re = re.compile(
        r"^(\S+Z)\s+进度\s+(\S+):\s+(\w+)\s*\|\s*解析\s+text=(\w+)\s+ann=(\w+)\s*\|\s*审核\s+text=(\w+)\s+ann=(\w+)"
    )
    coarse_re = re.compile(r"^(\S+Z)\s+进度\s+(\S+):\s+(\w+)")

    for ln in scoped:
        m0 = re.match(r"^(\S+Z)\s", ln)
        if not m0:
            continue
        ts = m0.group(1)
        t = _to_sec(ts)
        if t0 is None and ("已入队" in ln or "等待 gateway" in ln or "开始 " in ln):
            t0 = t
        if f"完成 {drawing_id}" in ln or f"失败 {drawing_id}" in ln:
            t_done = t

        m = prog_re.match(ln)
        if m:
            jid = m.group(2)
            if job_ids and jid not in job_ids:
                continue
            st, pt, pa, at, aa = m.group(3), m.group(4), m.group(5), m.group(6), m.group(7)
            if st == "PARSING":
                seen_parsing = True
            if seen_parsing and st == "AUDITING" and parse_end is None:
                parse_end = t
                audit_start = t
            if st == "DONE":
                t_done = t
            mapping = {
                "parse_text": pt,
                "parse_ann": pa,
                "audit_text": at,
                "audit_ann": aa,
            }
            for key, raw in mapping.items():
                s = str(raw or "").lower()
                prev = seen_status.get(key)
                seen_status[key] = s
                if s == "skipped":
                    skipped.add(key)
                    continue
                if s == "running" and key not in started and key not in skipped:
                    started[key] = t
                if s in ("done", "failed") and key not in finished and key not in skipped:
                    if key in started:
                        finished[key] = t
                    elif prev in (None, "pending") and s == "done":
                        skipped.add(key)
            continue

        m2 = coarse_re.match(ln)
        if m2:
            jid = m2.group(2)
            if job_ids and jid not in job_ids:
                continue
            st = m2.group(3)
            if st == "PARSING":
                seen_parsing = True
            if seen_parsing and st == "AUDITING" and parse_end is None:
                parse_end = t
                audit_start = t
            if st == "DONE":
                t_done = t

    out = dict(empty)
    for key in track_keys:
        if key in skipped:
            continue
        if key in started and key in finished:
            out[f"{key}_sec"] = round(finished[key] - started[key], 2)

    parse_parts = [out["parse_text_sec"], out["parse_ann_sec"]]
    audit_parts = [out["audit_text_sec"], out["audit_ann_sec"]]
    parse_vals = [x for x in parse_parts if x is not None]
    audit_vals = [x for x in audit_parts if x is not None]
    if parse_vals:
        out["parse_sec"] = round(sum(parse_vals), 2)
    elif t0 is not None and parse_end is not None:
        out["parse_sec"] = round(parse_end - t0, 2)
    if audit_vals:
        out["audit_sec"] = round(sum(audit_vals), 2)
    elif t_done is not None and audit_start is not None:
        out["audit_sec"] = round(t_done - audit_start, 2)
    if t0 is not None and t_done is not None:
        out["total_sec"] = round(t_done - t0, 2)
    return out


def _merge_stage_timings(
    stored: Optional[Dict[str, Any]],
    from_log: Dict[str, Optional[float]],
) -> Dict[str, Optional[float]]:
    """优先用 wait 阶段写入的 stages，缺项再用日志回填。"""
    keys = (
        "parse_text_sec",
        "parse_ann_sec",
        "audit_text_sec",
        "audit_ann_sec",
        "parse_sec",
        "audit_sec",
        "queue_wait_sec",
        "active_sec",
        "elapsed_with_queue_sec",
        "total_sec",
    )
    out: Dict[str, Optional[float]] = {k: None for k in keys}
    src = dict(from_log or {})
    if isinstance(stored, dict):
        for k in keys:
            v = stored.get(k)
            if v is not None:
                try:
                    src[k] = float(v)
                except (TypeError, ValueError):
                    pass
    for k in keys:
        v = src.get(k)
        if v is None:
            continue
        try:
            out[k] = round(float(v), 2)
        except (TypeError, ValueError):
            continue
    # 汇总
    if out["parse_sec"] is None:
        parts = [out["parse_text_sec"], out["parse_ann_sec"]]
        vals = [x for x in parts if x is not None]
        if vals:
            out["parse_sec"] = round(sum(vals), 2)
    if out["audit_sec"] is None:
        parts = [out["audit_text_sec"], out["audit_ann_sec"]]
        vals = [x for x in parts if x is not None]
        if vals:
            out["audit_sec"] = round(sum(vals), 2)
    # 展示用 total：优先有效处理时间，避免把排队等待算进「总耗时」误导
    if out["active_sec"] is not None:
        out["total_sec"] = out["active_sec"]
    elif out["total_sec"] is None and out["parse_sec"] is not None and out["audit_sec"] is not None:
        out["total_sec"] = round(float(out["parse_sec"]) + float(out["audit_sec"]), 2)
    return out


def _inject_timeline_durations(nodes: List[Dict[str, Any]], timings: Dict[str, Optional[float]]) -> None:
    """为流程树节点写入分轨耗时；仅终态(done/failed)写秒数，wait/running 不写，避免假占位。"""

    def _walk(ns: List[Dict[str, Any]]) -> None:
        for n in ns or []:
            nid = str(n.get("id") or "")
            st = str(n.get("state") or "")
            if st in ("wait", "running", "skip"):
                n.pop("duration_sec", None)
                if st == "skip":
                    pass
                kids = n.get("children")
                if isinstance(kids, list) and kids:
                    _walk(kids)
                continue
            if nid == "parse_text":
                n["duration_sec"] = timings.get("parse_text_sec")
            elif nid == "parse_ann":
                n["duration_sec"] = timings.get("parse_ann_sec")
            elif nid == "audit_text":
                n["duration_sec"] = timings.get("audit_text_sec")
            elif nid == "audit_ann":
                n["duration_sec"] = timings.get("audit_ann_sec")
            elif nid == "parse":
                n["duration_sec"] = timings.get("parse_sec")
            elif nid == "audit":
                n["duration_sec"] = timings.get("audit_sec")
            elif nid == "audit_result":
                # 结果行用有效处理时间，不含本地排队
                n["duration_sec"] = timings.get("active_sec") or timings.get("total_sec")
            kids = n.get("children")
            if isinstance(kids, list) and kids:
                _walk(kids)

    _walk(nodes)


def _bbox_from_points(points: Any) -> Optional[List[float]]:
    if not points or not isinstance(points, list):
        return None
    xs: List[float] = []
    ys: List[float] = []
    for p in points:
        if isinstance(p, (list, tuple)) and len(p) >= 2:
            xs.append(float(p[0]))
            ys.append(float(p[1]))
    if not xs:
        return None
    return [min(xs), min(ys), max(xs), max(ys)]


def _size_pair(size: Optional[Dict[str, Any]]) -> tuple:
    if not isinstance(size, dict):
        return (0.0, 0.0)
    return (float(size.get("width") or 0), float(size.get("height") or 0))


def _scale_bbox(
    bbox: Optional[List[float]],
    src: tuple,
    dst: tuple,
) -> Optional[List[float]]:
    """将 bbox 从 src(w,h) 坐标系缩放到 dst(w,h)。"""
    if not bbox or len(bbox) < 4:
        return bbox
    sw, sh = src
    dw, dh = dst
    if sw <= 0 or sh <= 0 or dw <= 0 or dh <= 0:
        return [float(x) for x in bbox[:4]]
    if abs(sw - dw) < 0.5 and abs(sh - dh) < 0.5:
        return [float(x) for x in bbox[:4]]
    sx, sy = dw / sw, dh / sh
    return [float(bbox[0]) * sx, float(bbox[1]) * sy, float(bbox[2]) * sx, float(bbox[3]) * sy]


def _remap_rows_bbox(rows: List[Dict[str, Any]], src: tuple, dst: tuple) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for r in rows:
        nr = dict(r)
        nr["bbox"] = _scale_bbox(r.get("bbox"), src, dst)
        out.append(nr)
    return out


def _image_wh(path: Path) -> tuple:
    try:
        from PIL import Image

        with Image.open(path) as im:
            w, h = im.size
            return (float(w), float(h))
    except Exception:  # noqa: BLE001
        return (0.0, 0.0)


def _infer_bbox_space(rows: List[Dict[str, Any]], display: tuple, layout: tuple) -> tuple:
    """根据 bbox 数值量级判断坐标空间（展示图 vs layout 渲染尺寸）。"""
    dw, dh = display
    lw, lh = layout
    max_v = 0.0
    for r in rows:
        bb = r.get("bbox")
        if bb and len(bb) >= 4:
            max_v = max(max_v, float(bb[0]), float(bb[1]), float(bb[2]), float(bb[3]))
    if max_v <= 0:
        return display
    # 明显超出展示图尺寸、更接近 layout 尺寸 → 按 layout 缩放
    if dw > 0 and max_v > dw * 1.08 and lw > dw:
        return layout
    return display


def _gt_labelme_rows(
    gt: Optional[Any],
    *,
    target_size: Optional[tuple] = None,
) -> List[Dict[str, Any]]:
    """LabelMe shapes → rows；可选缩放到 target_size（与展示图对齐）。"""
    if not isinstance(gt, dict):
        return []
    shapes = gt.get("shapes") or []
    src = (float(gt.get("imageWidth") or 0), float(gt.get("imageHeight") or 0))
    dst = target_size or src
    rows: List[Dict[str, Any]] = []
    for i, s in enumerate(shapes or []):
        if not isinstance(s, dict):
            continue
        bbox = _bbox_from_points(s.get("points"))
        bbox = _scale_bbox(bbox, src, dst) if bbox else None
        label = str(s.get("label") or "")
        rows.append(
            {
                "id": f"gt_{i}",
                "label": label,
                "region_type": label,
                "bbox": bbox,
                "shape_type": s.get("shape_type"),
                "kind": "layout_region",
            }
        )
    return rows


def _gt_text_ocr_rows(gt: Optional[Any]) -> List[Dict[str, Any]]:
    if not gt:
        return []
    if isinstance(gt, dict) and isinstance(gt.get("lines"), list):
        src = gt.get("lines")
    elif isinstance(gt, list):
        src = gt
    else:
        return []
    rows: List[Dict[str, Any]] = []
    for i, line in enumerate(src):
        if not isinstance(line, dict):
            continue
        bbox = line.get("box_page") or line.get("bbox")
        rows.append(
            {
                "id": f"gt_ocr_{i}",
                "label": str(line.get("text") or "")[:64],
                "text": line.get("text"),
                "bbox": bbox,
                "kind": "ocr_line",
            }
        )
    return rows


def _gt_text_field_rows(gt: Optional[Any]) -> List[Dict[str, Any]]:
    if not isinstance(gt, dict):
        return []
    return _text_field_rows(gt.get("text_areas") or gt, None)


def _gt_annotation_rows(
    gt: Optional[Any],
    *,
    target_size: Optional[tuple] = None,
) -> List[Dict[str, Any]]:
    if isinstance(gt, dict):
        anns = gt.get("annotations") or gt.get("shapes")
        src = (float(gt.get("imageWidth") or 0), float(gt.get("imageHeight") or 0))
    elif isinstance(gt, list):
        anns = gt
        src = (0.0, 0.0)
    else:
        anns = []
        src = (0.0, 0.0)
    dst = target_size or src
    rows: List[Dict[str, Any]] = []
    for i, ann in enumerate(anns or []):
        if not isinstance(ann, dict):
            continue
        bbox = ann.get("bbox") or ann.get("box_page") or _bbox_from_points(ann.get("points"))
        bbox = _scale_bbox(bbox, src, dst) if bbox and src[0] > 0 else bbox
        rows.append(
            {
                "id": str(ann.get("annotation_id") or ann.get("id") or f"gt_ann_{i}"),
                "label": str(ann.get("class_name") or ann.get("label") or "标注"),
                "content": ann.get("content"),
                "bbox": bbox,
                "vlm_json": ann.get("vlm_json"),
                "vlm_summary": ann.get("vlm_summary"),
                "kind": "annotation",
            }
        )
    return rows


def _gt_ocr_region_rows(
    ocr_regions_doc: Optional[Any],
    *,
    image_size: Optional[tuple] = None,
    target_size: Optional[tuple] = None,
) -> List[Dict[str, Any]]:
    """OCR 区检（ocr_regions.json）→ GT-F 展示行。

    与 annotation_ocr.json 不同槽位：上传 ``_ocr_det`` 落盘于此，挂 instances 的同时可在标注区 OCR 真值页查看。
    """
    if isinstance(ocr_regions_doc, dict):
        regions = ocr_regions_doc.get("regions") or []
    elif isinstance(ocr_regions_doc, list):
        regions = ocr_regions_doc
    else:
        return []
    src = image_size or (0.0, 0.0)
    dst = target_size or src
    rows: List[Dict[str, Any]] = []
    for i, reg in enumerate(regions):
        if not isinstance(reg, dict):
            continue
        bbox = reg.get("bbox")
        if bbox and src[0] > 0 and dst and dst[0] > 0:
            bbox = _scale_bbox(bbox, src, dst)
        text = str(reg.get("content") or reg.get("text") or "")
        rows.append(
            {
                "id": str(reg.get("gt_ocr_id") or f"ocr_{i:04d}"),
                "label": str(reg.get("label") or "OCR"),
                "label_zh": "OCR 区",
                "text": text,
                "content": text,
                "bbox": bbox,
                "kind": "ocr_region",
                "source": "ocr_regions",
            }
        )
    return rows


def _gt_audit_rows(gt_map: Dict[str, Any]) -> List[Dict[str, Any]]:
    """兼容旧调用；完整展示行由 _build_audit_stage 内组装。"""
    rows: List[Dict[str, Any]] = []
    for rid, gt in (gt_map or {}).items():
        if not gt:
            continue
        instances = gt.get("per_annotation") or []
        if instances:
            for i, inst in enumerate(instances):
                if not isinstance(inst, dict):
                    continue
                rows.append(
                    {
                        "id": str(inst.get("gt_id") or f"{rid}_{i}"),
                        "rule_id": rid,
                        "expected": str(inst.get("expected") or gt.get("expected_status") or "PASS").upper(),
                        "annotation_id": inst.get("annotation_id") or "",
                        "bbox": inst.get("bbox"),
                        "notes": "",
                        "kind": "audit_instance",
                        "rule_kind": "annotation",
                    }
                )
        else:
            rows.append(
                {
                    "id": rid,
                    "rule_id": rid,
                    "expected": str(gt.get("expected_status") or "PASS").upper(),
                    "notes": "",
                    "kind": "audit_rule",
                    "rule_kind": "text",
                }
            )
    return rows


def _enrich_gt_audit_rows(
    audit_rows: List[Dict[str, Any]],
    gt_map: Dict[str, Any],
) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """组装真值 GT 展示行 + overlay（供双向高亮）。"""
    rows: List[Dict[str, Any]] = []
    overlay: List[Dict[str, Any]] = []
    for ar in audit_rows:
        rid = str(ar.get("rule_id") or "")
        gt = (gt_map or {}).get(rid) or {}
        if not gt:
            continue
        rule_name = str(ar.get("rule_name") or rid)
        prompt = str(ar.get("audit_prompt") or "").strip()
        is_ann = bool(ar.get("supports_instance_gt")) or "ANNOTATION" in str(ar.get("rule_type") or "").upper()
        details = [d for d in (ar.get("details") or []) if isinstance(d, dict)]
        instances = [x for x in (gt.get("per_annotation") or []) if isinstance(x, dict)]

        if is_ann and instances:
            for i, inst in enumerate(instances):
                aid = str(inst.get("annotation_id") or "")
                bbox = inst.get("bbox")
                if isinstance(bbox, list) and len(bbox) >= 4:
                    bbox = [float(x) for x in bbox[:4]]
                else:
                    bbox = None
                hit = _match_gt_instance(details, annotation_id=aid, bbox=bbox) if details else None
                # details 用 annotation_id/bbox 字段名不同，再扫一遍
                if not hit:
                    best = None
                    best_iou = 0.5
                    for d in details:
                        if aid and str(d.get("annotation_id") or "") == aid:
                            hit = d
                            break
                        iou = _bbox_iou(bbox, d.get("bbox"))
                        if iou >= best_iou:
                            best = d
                            best_iou = iou
                    if not hit:
                        hit = best
                oid = str((hit or {}).get("id") or inst.get("gt_id") or f"gtc_{rid}_{i}")
                cat = str(
                    (hit or {}).get("area_label")
                    or inst.get("class_name")
                    or ar.get("target")
                    or "标注"
                )
                inst_label = str(
                    (hit or {}).get("content")
                    or inst.get("content")
                    or aid
                    or "—"
                )
                if not bbox and hit and hit.get("bbox"):
                    bbox = hit.get("bbox")
                rows.append(
                    {
                        "id": oid,
                        "rule_id": rid,
                        "rule_name": rule_name,
                        "audit_prompt": prompt,
                        "rule_kind": "annotation",
                        "kind": "audit_instance",
                        "category_zh": cat,
                        "instance_label": inst_label,
                        "annotation_id": aid,
                        "expected": str(inst.get("expected") or gt.get("expected_status") or "PASS").upper(),
                        "bbox": bbox,
                        "notes": "",
                    }
                )
                if bbox and len(bbox) >= 4:
                    overlay.append({"id": oid, "label": inst_label or cat, "bbox": bbox, "kind": "audit_gt"})
        elif is_ann:
            # 标注规则但尚未写入 per_annotation：仍归标注区，避免误入「文本区域规则」
            d0 = details[0] if details else {}
            oid = str(d0.get("id") or f"gtc_{rid}")
            cat = str(d0.get("area_label") or ar.get("target") or "标注")
            inst_label = str(d0.get("content") or d0.get("annotation_id") or cat or "—")
            bbox = d0.get("bbox")
            rows.append(
                {
                    "id": oid,
                    "rule_id": rid,
                    "rule_name": rule_name,
                    "audit_prompt": prompt,
                    "rule_kind": "annotation",
                    "kind": "audit_instance",
                    "category_zh": cat,
                    "instance_label": inst_label,
                    "annotation_id": str(d0.get("annotation_id") or ""),
                    "expected": str(gt.get("expected_status") or "PASS").upper(),
                    "bbox": bbox,
                    "notes": "",
                }
            )
            if bbox and isinstance(bbox, list) and len(bbox) >= 4:
                overlay.append({"id": oid, "label": inst_label or cat, "bbox": bbox, "kind": "audit_gt"})
        else:
            d0 = details[0] if details else {}
            oid = str(d0.get("id") or rid)
            area = str(d0.get("area_label") or _area_display_label(str(ar.get("target") or "")) or "—")
            bbox = d0.get("bbox")
            rows.append(
                {
                    "id": oid,
                    "rule_id": rid,
                    "rule_name": rule_name,
                    "audit_prompt": prompt,
                    "rule_kind": "text",
                    "kind": "audit_rule",
                    "category_zh": "",
                    "instance_label": area,
                    "annotation_id": "",
                    "expected": str(gt.get("expected_status") or "PASS").upper(),
                    "bbox": bbox,
                    "notes": "",
                }
            )
            if bbox and len(bbox) >= 4:
                overlay.append({"id": oid, "label": area, "bbox": bbox, "kind": "audit_gt"})
    return rows, overlay


def _norm_box_to_page(box: Any, page_size: Optional[Dict[str, Any]]) -> Optional[List[float]]:
    """0–1000 归一化框 → 页像素坐标；若已是像素则原样返回。"""
    if not box or not isinstance(box, (list, tuple)) or len(box) < 4:
        return None
    vals = [float(x) for x in box[:4]]
    pw = float((page_size or {}).get("width") or 0)
    ph = float((page_size or {}).get("height") or 0)
    if not pw or not ph:
        return vals
    if max(vals) <= 1000.5:
        return [vals[0] / 1000.0 * pw, vals[1] / 1000.0 * ph, vals[2] / 1000.0 * pw, vals[3] / 1000.0 * ph]
    return vals


def _area_display_label(area: str) -> str:
    m = {
        "title_block": "标题栏",
        "bom": "明细表",
        "revisions": "变更区",
        "technical_requirements": "技术要求",
        "note": "注记",
        "table": "表格",
        "drawing": "绘图区",
    }
    return m.get(str(area or ""), str(area or "—"))


def _text_area_bbox_map(
    coord_meta: Optional[Dict[str, Any]], page_size: Dict[str, Any]
) -> Dict[str, List[float]]:
    """文本区 target → 展示图像素 bbox（取第一框）。"""
    out: Dict[str, List[float]] = {}
    for area_key, val in ((coord_meta or {}).get("text_area_regions") or {}).items():
        boxes: List[Any] = []
        if isinstance(val, list) and len(val) == 4 and all(isinstance(x, (int, float)) for x in val):
            boxes = [val]
        elif isinstance(val, list):
            boxes = [x for x in val if isinstance(x, list) and len(x) == 4]
        if not boxes:
            continue
        px = _norm_box_to_page(boxes[0], page_size)
        if px:
            out[str(area_key)] = px
    return out


def _push_overlay(
    overlay_items: List[Dict[str, Any]],
    *,
    oid: str,
    label: str,
    bboxes: List[List[float]],
) -> None:
    if not bboxes:
        return
    overlay_items.append({"id": oid, "label": label, "bbox": bboxes[0], "kind": "audit_region"})
    for j, bb in enumerate(bboxes[1:], start=1):
        overlay_items.append(
            {"id": f"{oid}_r{j}", "label": label, "bbox": bb, "kind": "audit_region", "parent_id": oid}
        )


def _build_audit_stage(
    results: List[Dict[str, Any]],
    gt_map: Dict[str, Any],
    page_size: Dict[str, Any],
    rule_prompts: Dict[str, str],
    *,
    image_asset: str,
    coord_meta: Optional[Dict[str, Any]] = None,
    annotations: Optional[List[Any]] = None,
    text_areas: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """模型审核 stage_view：规则卡 + 实例/行明细。

    - 标注类：优先 item_details（PASS+FAIL）
    - 文本类：若有 item_details（明细/变更 item 粒度）同样优先展示全部行；
      否则回退 issue_list（仅 FAIL）或整区摘要
    """
    from drawing_review_service.parse.field_locator import locate_text_field

    area_bbox = _text_area_bbox_map(coord_meta, page_size)
    ann_by_id: Dict[str, Dict[str, Any]] = {}
    ann_bbox: Dict[str, List[float]] = {}
    for ann in annotations or []:
        if not isinstance(ann, dict):
            continue
        aid = str(ann.get("annotation_id") or "")
        bb = ann.get("bbox") or ann.get("box_page")
        if aid and bb and len(bb) >= 4:
            ann_bbox[aid] = [float(x) for x in bb[:4]]
            ann_by_id[aid] = ann

    audit_rows: List[Dict[str, Any]] = []
    overlay_items: List[Dict[str, Any]] = []
    text_match = text_total = 0
    ann_match = ann_total = 0
    for r0 in results:
        if not isinstance(r0, dict):
            continue
        r = _coerce_legacy_skip_result(r0)
        rid = str(r.get("rule_id") or "")
        pred_st = str(r.get("audit_status") or "").upper()
        gt = gt_map.get(rid) or {}
        gt_instances = [x for x in (gt.get("per_annotation") or []) if isinstance(x, dict)]
        has_gt_file = bool(gt)
        pending_review = bool(gt.get("pending_review")) if has_gt_file else False
        # 待定不算已确认真值：不进正确率分母 / 对错判定
        has_gt = has_gt_file and not pending_review
        exp = str(gt.get("expected_status") or "PASS").upper() if has_gt_file else ""

        rule_type = str(r.get("rule_type") or "")
        is_ann_rule = "ANNOTATION" in rule_type.upper()
        rule_target = str(r.get("target") or "")

        # 优先 item_details（标注实例 / 文本 item 轮询均含 PASS+FAIL）。
        # area 整区审核无 item_details，仅有 issue_list：勿按字段展成多行（否则像 item）。
        raw_items: List[Dict[str, Any]] = []
        if r.get("item_details"):
            for item in r.get("item_details") or []:
                if isinstance(item, dict):
                    raw_items.append(item)
        elif is_ann_rule and r.get("issue_list"):
            # 标注规则：issue 仍可作明细行回退
            for issue in r.get("issue_list") or []:
                if isinstance(issue, dict):
                    raw_items.append({**issue, "item_status": issue.get("item_status") or "FAIL"})

        detail_rows: List[Dict[str, Any]] = []
        if raw_items:
            area_rows: List[Any] = []
            if not is_ann_rule and isinstance(text_areas, dict) and rule_target:
                maybe = text_areas.get(rule_target) or []
                if isinstance(maybe, list):
                    area_rows = maybe

            for i, item in enumerate(raw_items):
                aid = str(item.get("annotation_id") or "")
                oid = f"audit_{rid}_{i}"
                boxes_src = item.get("box_regions") or (
                    [item.get("box_page_norm")] if item.get("box_page_norm") else []
                )
                bboxes: List[List[float]] = []
                for b in boxes_src:
                    px = _norm_box_to_page(b, page_size)
                    if px:
                        bboxes.append(px)
                if not bboxes and aid in ann_bbox:
                    bboxes = [ann_bbox[aid]]
                area = str(item.get("target_area") or rule_target or "")
                fname = str(item.get("field_name") or item.get("item_ref") or "")
                # 文本行：按 row:N / field_name 回落坐标（避免只展示 FAIL 时才有框）
                if not bboxes and area_rows and fname:
                    loc = locate_text_field(area or rule_target, area_rows, fname)
                    if loc is not None and loc[1] and not (
                        loc[1][0] == loc[1][1] == loc[1][2] == loc[1][3] == 0.0
                    ):
                        px = _norm_box_to_page(loc[1], page_size)
                        if px:
                            bboxes = [px]
                if not bboxes and (area or rule_target) in area_bbox:
                    bboxes = [area_bbox[area or rule_target]]
                ann = ann_by_id.get(aid) or {}
                if is_ann_rule:
                    label_zh = _annotation_label_zh(ann) if ann else (aid or "审核区")
                else:
                    base = _area_display_label(area or rule_target) if (area or rule_target) else "文本区"
                    label_zh = f"{base} · {fname}" if fname else base
                content = str(ann.get("content") or item.get("content") or "")
                bbox0 = bboxes[0] if bboxes else None
                gt_hit = _match_gt_instance(gt_instances, annotation_id=aid, bbox=bbox0)
                item_st = str(item.get("item_status") or item.get("status") or "—").upper()
                gt_exp = str((gt_hit or {}).get("expected") or "").upper() if gt_hit else ""
                # 多实例：只看该实例自己的 pending；勿用规则级 pending 覆盖已确认实例
                if gt_hit:
                    inst_pending = bool(gt_hit.get("pending_review"))
                elif pending_review and not gt_instances:
                    inst_pending = True
                else:
                    inst_pending = False
                _push_overlay(overlay_items, oid=oid, label=label_zh, bboxes=bboxes)
                detail_rows.append(
                    {
                        "id": oid,
                        "annotation_id": aid,
                        "field_name": fname,
                        "target_area": area or rule_target,
                        "area_label": label_zh,
                        "content": content,
                        "item_status": item_st,
                        "reason": item.get("reason") or "",
                        "bbox": bbox0,
                        "class_name": ann.get("class_name") or r.get("target") or "",
                        "gt_expected": gt_exp or None,
                        "gt_id": (gt_hit or {}).get("gt_id") or "",
                        "has_gt_instance": bool(gt_hit) and not inst_pending,
                        "pending_review": inst_pending,
                        "has_gt_file": bool(gt_hit),
                    }
                )
        else:
            # area 整区（或无明细）：单行展示整块区域；issue_list 拼进说明，不展开为多行
            summary = str(r.get("audit_summary") or "").strip()
            area = str(r.get("target") or "")
            issue_bits: List[str] = []
            for issue in r.get("issue_list") or []:
                if not isinstance(issue, dict):
                    continue
                fname = str(issue.get("field_name") or "").strip()
                reason = str(issue.get("reason") or "").strip()
                if fname and reason:
                    issue_bits.append(f"{fname}: {reason}")
                elif reason:
                    issue_bits.append(reason)
                elif fname:
                    issue_bits.append(fname)
            if issue_bits:
                joined = "；".join(issue_bits[:12])
                if len(issue_bits) > 12:
                    joined += f" …另有 {len(issue_bits) - 12} 条"
                summary = f"{summary}｜问题：{joined}".strip("｜") if summary else f"问题：{joined}"
            oid = f"audit_{rid}_sum"
            bbox = area_bbox.get(area)
            if bbox:
                _push_overlay(
                    overlay_items,
                    oid=oid,
                    label=_area_display_label(area),
                    bboxes=[bbox],
                )
            detail_rows.append(
                {
                    "id": oid,
                    "annotation_id": "",
                    "field_name": "",
                    "target_area": area,
                    "area_label": _area_display_label(area),
                    "content": "",
                    "item_status": pred_st or "—",
                    "reason": summary or "（无详细说明）",
                    "bbox": bbox,
                    "class_name": "",
                    "gt_expected": exp if has_gt_file else None,
                    "gt_id": "",
                    "has_gt_instance": has_gt and not is_ann_rule,
                    "pending_review": pending_review and not is_ann_rule,
                    "has_gt_file": has_gt_file and not is_ann_rule,
                    "issues": [
                        {
                            "field_name": str(x.get("field_name") or ""),
                            "reason": str(x.get("reason") or ""),
                        }
                        for x in (r.get("issue_list") or [])
                        if isinstance(x, dict)
                    ],
                }
            )

        # 正确率：仅计送审(PASS/FAIL)；SKIP=未送审不进分母
        # 标注规则：规则级 pred 与条目结论对齐（全 SKIP→SKIP；有 FAIL→FAIL；否则 PASS）
        if is_ann_rule and detail_rows:
            item_sts = [str(d.get("item_status") or "").upper() for d in detail_rows]
            if any(s == "FAIL" for s in item_sts):
                pred_st = "FAIL"
            elif any(s == "PASS" for s in item_sts):
                pred_st = "PASS"
            elif item_sts and all(s == "SKIP" for s in item_sts):
                pred_st = "SKIP"
        # 有真值时：pred==expected 即正确（含 SKIP==SKIP，供对错筛选；正确率另口径）
        ok = has_gt and pred_st == exp and exp in GT_C_STATUSES

        inst_match = inst_total = 0
        if is_ann_rule:
            for d in detail_rows:
                if not (d.get("annotation_id") or d.get("bbox")):
                    continue
                if not d.get("has_gt_instance"):
                    continue
                exp_i = str(d.get("gt_expected") or "").upper()
                item_st = str(d.get("item_status") or "").upper()
                # 未送审(SKIP)或真值非送审结论：不计入正确率
                if item_st not in GT_C_AUDITED or exp_i not in GT_C_AUDITED:
                    continue
                ann_total += 1
                inst_total += 1
                if item_st == exp_i:
                    ann_match += 1
                    inst_match += 1
        else:
            if has_gt and pred_st in GT_C_AUDITED and exp in GT_C_AUDITED:
                text_total += 1
                if pred_st == exp:
                    text_match += 1

        audit_rows.append(
            {
                "id": rid,
                "rule_id": rid,
                "rule_name": r.get("rule_name") or rid,
                "rule_type": rule_type,
                "target": r.get("target") or "",
                "severity": r.get("severity") or "",
                "pred": pred_st,
                "expected": exp or "—",
                "match": ok,
                "issue_count": len(r.get("issue_list") or []),
                "has_gt": has_gt,
                "has_gt_file": has_gt_file,
                "pending_review": pending_review,
                "has_instance_gt": bool(gt_instances),
                "instance_accuracy": {
                    "match": inst_match,
                    "total": inst_total,
                    "rate": round(inst_match / inst_total, 4) if inst_total else None,
                },
                "elapsed_sec": r.get("elapsed_sec"),
                "audit_summary": r.get("audit_summary") or "",
                "modification_suggestion": r.get("modification_suggestion") or "",
                "audit_prompt": rule_prompts.get(rid) or "",
                "details": detail_rows,
                "supports_instance_gt": is_ann_rule and bool(detail_rows) and any(
                    d.get("annotation_id") or d.get("bbox") for d in detail_rows
                ),
            }
        )

    gt_rows, gt_overlay_items = _enrich_gt_audit_rows(audit_rows, gt_map)
    return {
        "id": "audit",
        "title": "模型审核",
        "gt_key": "C",
        "panel": "audit",
        "image_asset": image_asset,
        "page_size": page_size,
        "overlay": {"items": overlay_items},
        "gt_overlay": {"items": gt_overlay_items},
        "pred_rows": audit_rows,
        "gt_rows": gt_rows,
        "gt_data": gt_map,
        "gt_present": any(gt_map.values()) if gt_map else False,
        "pred": {
            "overall_status": "",
            "rows": audit_rows,
            "accuracy": {
                "text": {
                    "match": text_match,
                    "total": text_total,
                    "rate": round(text_match / text_total, 4) if text_total else None,
                },
                "annotation": {
                    "match": ann_match,
                    "total": ann_total,
                    "rate": round(ann_match / ann_total, 4) if ann_total else None,
                },
            },
        },
    }


def _layout_overlay_items(coord_meta: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return _layout_region_items(coord_meta)


def _annotation_overlay_items(annotations: Optional[List[Any]]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for ann in annotations or []:
        if not isinstance(ann, dict):
            continue
        bbox = ann.get("bbox") or ann.get("box_page") or ann.get("box_page_norm")
        if not bbox or len(bbox) < 4:
            continue
        items.append(
            {
                "id": ann.get("annotation_id") or "",
                "label": ann.get("class_name") or ann.get("attribute") or "ann",
                "bbox": [float(x) for x in bbox[:4]],
                "kind": "annotation",
            }
        )
    return items[:800]


class RunStore:
    def __init__(
        self,
        runs_dir: Path,
        datasets: DatasetStore,
        gateway: GatewayClient,
    ) -> None:
        self.runs_dir = Path(runs_dir)
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.datasets = datasets
        self.gateway = gateway
        self._lock = threading.Lock()
        self._threads: Dict[str, threading.Thread] = {}
        self._rule_prompts_cache: Optional[Dict[str, str]] = None
        self._rule_prompts_at: float = 0.0

    def _cached_rule_prompts(self) -> Dict[str, str]:
        """gateway list_rules 结果短缓存，避免每张图 trace 都打一遍。"""
        now = time.time()
        if self._rule_prompts_cache is not None and (now - self._rule_prompts_at) < 60.0:
            return self._rule_prompts_cache
        prompts: Dict[str, str] = {}
        try:
            for rule in self.gateway.list_rules():
                rid = str(rule.get("rule_id") or "")
                if rid:
                    prompts[rid] = str(rule.get("audit_prompt") or "").strip()
        except Exception:  # noqa: BLE001
            prompts = self._rule_prompts_cache or {}
        self._rule_prompts_cache = prompts
        self._rule_prompts_at = now
        return prompts

    def list_runs(self) -> List[Dict[str, Any]]:
        out = []
        for p in sorted(self.runs_dir.iterdir(), reverse=True):
            if not p.is_dir() or p.name.startswith(".") or p.name.startswith("example_"):
                continue
            man = self._read_manifest(p)
            if not man:
                continue
            out.append(
                {
                    "run_id": man.get("run_id") or p.name,
                    "name": man.get("name") or man.get("run_id"),
                    "dataset_id": man.get("dataset_id"),
                    "package_ids": man.get("package_ids") or [],
                    "package_names": man.get("package_names") or [],
                    "status": man.get("status"),
                    "created_at": man.get("created_at"),
                    "updated_at": man.get("updated_at"),
                    "progress": man.get("progress") or {},
                    "rules_hash": man.get("rules_hash") or "",
                    "model": _model_summary_for_list(man),
                    "latency": latency_from_manifest(man).get("wall_clock"),
                    "audit_source": man.get("audit_source") or "pred",
                    "reuse_parse": bool(man.get("reuse_parse")),
                }
            )
        return out

    def get_run(self, run_id: str) -> Dict[str, Any]:
        root = self._root(run_id)
        man = self._read_manifest(root) or {}
        if not man:
            raise FileNotFoundError(run_id)
        man = dict(man)
        man["path"] = str(root)
        man["log_tail"] = self._read_log_tail(root, 200)
        man["latency"] = latency_from_manifest(man)
        man["pipeline_status"] = self.build_pipeline_status(man)
        man["run_timeline"] = self.build_run_timeline(man, man["pipeline_status"])
        return man

    def build_pipeline_status(self, man: Dict[str, Any]) -> Dict[str, Any]:
        """Run 页结构化进度：解析/审核双轨 + gateway job 状态。"""
        progress = man.get("progress") or {}
        current = str(progress.get("current") or "")
        drawings = man.get("drawings") or []
        entry = next((d for d in drawings if str(d.get("drawing_id")) == current), None)
        if not entry and drawings:
            entry = drawings[-1]
        run_status = str(man.get("status") or "")
        out: Dict[str, Any] = {
            "run_status": run_status,
            "current_drawing": current,
            "progress": progress,
            "gateway_jobs": [],
            "parse_tracks": {},
            "audit_tracks": {},
            "job_status": "",
            "updated_at": man.get("updated_at") or "",
        }
        if not entry:
            return out

        job_ids = list(entry.get("gateway_job_ids") or [])
        jobs: List[Dict[str, Any]] = []
        if run_status in {"PENDING", "RUNNING"} and job_ids:
            for jid in job_ids:
                try:
                    jobs.append(self.gateway.get_job(jid))
                except Exception as exc:  # noqa: BLE001
                    jobs.append({"job_id": jid, "status": "UNKNOWN", "error": str(exc)})
        else:
            jobs = self._jobs_meta_from_drawing(man.get("run_id") or "", str(entry.get("drawing_id")), job_ids)

        now = time.time()
        parse_acc: Dict[str, str] = {}
        audit_acc: Dict[str, str] = {}
        latest_updated = ""
        for job in jobs:
            ps = job.get("parse_status") or {}
            aus = job.get("audit_status") or {}
            for k in ("text", "annotations"):
                if k in ps:
                    parse_acc[k] = str(ps.get(k) or "pending")
                if k in aus:
                    audit_acc[k] = str(aus.get(k) or "pending")
            latest_updated = str(job.get("updated_at") or latest_updated or "")
            out["gateway_jobs"].append(
                {
                    "job_id": job.get("job_id"),
                    "status": job.get("status"),
                    "page": job.get("page_1based"),
                    "error": job.get("error_message") or job.get("error"),
                }
            )
        out["job_status"] = str((jobs[0] or {}).get("status") or "") if jobs else ""
        out["updated_at"] = latest_updated or out["updated_at"]
        out["parse_tracks"] = {
            k: _track_badge(parse_acc.get(k, "pending"), updated_at=latest_updated, now=now)
            for k in ("text", "annotations")
        }
        out["audit_tracks"] = {
            k: _track_badge(audit_acc.get(k, "pending"), updated_at=latest_updated, now=now)
            for k in ("text", "annotations")
        }
        timing = entry.get("timing") or {}
        if timing.get("wall_sec"):
            out["wall_sec"] = timing.get("wall_sec")
        out["drawing_status"] = entry.get("status")
        out["audit_overall"] = entry.get("audit_overall")
        out["failure_class"] = entry.get("failure_class")
        return out

    def build_run_timeline(self, man: Dict[str, Any], ps: Dict[str, Any]) -> Dict[str, Any]:
        """Run 页流程节点树：解析 → 审核 → 汇总（贴近 gateway 双轨语义）。

        多图并行时：每张 RUNNING 图各自拉 gateway job 状态，不再只展示「当前一张」。
        """
        progress = man.get("progress") or {}
        drawings = man.get("drawings") or []
        rule_count = len(man.get("rule_ids") or [])
        pkg_names = man.get("package_names") or man.get("package_ids") or []
        total = int(progress.get("total") or len(drawings) or 0)
        run_status = str(man.get("status") or "")
        current = str(progress.get("current") or "")

        log_text = ""
        run_id = str(man.get("run_id") or "")
        if run_id:
            for lp in (self.runs_dir / run_id / "logs" / "run.log", self.runs_dir / run_id / "run.log"):
                if lp.is_file():
                    try:
                        log_text = lp.read_text(encoding="utf-8")[-80000:]
                        break
                    except OSError:
                        log_text = ""

        header = f"开始审核：{total} 个文件，{len(pkg_names)} 个规则包（{rule_count} 条规则）"
        rows: List[Dict[str, Any]] = []
        for i, entry in enumerate(drawings):
            did = str(entry.get("drawing_id") or "")
            entry_st = str(entry.get("status") or "")
            stages = (entry.get("timing") or {}).get("stages") or {}
            # 未完成的图不要用日志回填（并发日志易串台）；以落盘 stages 为准
            from_log = (
                _parse_drawing_phase_timings(log_text, did)
                if entry_st in {"DONE", "FAILED"}
                else {
                    "parse_text_sec": None,
                    "parse_ann_sec": None,
                    "audit_text_sec": None,
                    "audit_ann_sec": None,
                    "parse_sec": None,
                    "audit_sec": None,
                    "queue_wait_sec": None,
                    "active_sec": None,
                    "total_sec": None,
                }
            )
            timings = _merge_stage_timings(stages if isinstance(stages, dict) else {}, from_log)
            wall = (entry.get("timing") or {}).get("wall_sec")
            # wall_sec 现为有效处理时间；旧数据可能含排队
            if timings.get("active_sec") is None and wall is not None:
                try:
                    timings["active_sec"] = round(float(wall), 2)
                except (TypeError, ValueError):
                    pass
            if timings.get("total_sec") is None and timings.get("active_sec") is not None:
                timings["total_sec"] = timings["active_sec"]
            # 含排队合计
            if timings.get("elapsed_with_queue_sec") is None:
                try:
                    a = timings.get("active_sec")
                    q = timings.get("queue_wait_sec")
                    if a is not None and q is not None:
                        timings["elapsed_with_queue_sec"] = round(float(a) + float(q), 2)
                except (TypeError, ValueError):
                    pass
            job_ids = list(entry.get("gateway_job_ids") or [])
            # 并行：RUNNING 的图各自拉轨状态；兼容旧逻辑用 pipeline_status 的 current
            use_live = entry_st == "RUNNING" and job_ids and run_status in {"PENDING", "RUNNING"}
            if use_live:
                live_ps = self._live_pipeline_for_drawing(run_id, entry)
                nodes = self._timeline_nodes_from_tracks(
                    live_ps.get("parse_tracks") or {},
                    live_ps.get("audit_tracks") or {},
                    live_ps.get("job_status") or "",
                    entry,
                    rule_count,
                    timings=timings,
                )
            elif did == current and ps and entry_st == "RUNNING":
                nodes = self._timeline_nodes_from_tracks(
                    ps.get("parse_tracks") or {},
                    ps.get("audit_tracks") or {},
                    ps.get("job_status") or "",
                    entry,
                    rule_count,
                    timings=timings,
                )
            else:
                nodes = self._timeline_nodes_from_entry(
                    entry, rule_count, timings=timings, run_id=run_id
                )
            rows.append(
                {
                    "index": f"{i + 1}/{total or len(drawings)}",
                    "drawing_id": did,
                    "status": entry.get("status"),
                    "nodes": nodes,
                    "wall_sec": wall,
                    "timings": timings,
                    "reuse_parse": bool(entry.get("reuse_parse")),
                }
            )
        footer = ""
        if run_status in {"DONE", "PARTIAL", "FAILED"} and total and (
            int(progress.get("done") or 0)
            + int(progress.get("failed") or 0)
            + int(progress.get("skipped") or 0)
        ) >= total:
            run_total = latency_from_manifest(man).get("run_total_sec")
            if run_total is not None:
                footer = f"全部文件处理完毕 · 本次实验总耗时 {run_total}s"
            else:
                footer = "全部文件处理完毕"
        return {"header": header, "drawings": rows, "footer": footer, "run_status": run_status}

    def _live_pipeline_for_drawing(self, run_id: str, entry: Dict[str, Any]) -> Dict[str, Any]:
        """单张 RUNNING 图的双轨快照（供并行进度树）。"""
        job_ids = list(entry.get("gateway_job_ids") or [])
        jobs: List[Dict[str, Any]] = []
        for jid in job_ids:
            try:
                jobs.append(self.gateway.get_job(jid))
            except Exception as exc:  # noqa: BLE001
                jobs.append({"job_id": jid, "status": "UNKNOWN", "error": str(exc)})
        now = time.time()
        parse_acc: Dict[str, str] = {}
        audit_acc: Dict[str, str] = {}
        latest_updated = ""
        for job in jobs:
            ps = job.get("parse_status") or {}
            aus = job.get("audit_status") or {}
            for k in ("text", "annotations"):
                if k in ps:
                    parse_acc[k] = str(ps.get(k) or "pending")
                if k in aus:
                    audit_acc[k] = str(aus.get(k) or "pending")
            latest_updated = str(job.get("updated_at") or latest_updated or "")
        return {
            "job_status": str((jobs[0] or {}).get("status") or "") if jobs else "",
            "parse_tracks": {
                k: _track_badge(parse_acc.get(k, "pending"), updated_at=latest_updated, now=now)
                for k in ("text", "annotations")
            },
            "audit_tracks": {
                k: _track_badge(audit_acc.get(k, "pending"), updated_at=latest_updated, now=now)
                for k in ("text", "annotations")
            },
        }

    @staticmethod
    def _track_label(raw: str) -> str:
        m = {
            "done": "成功",
            "running": "进行中",
            "pending": "等待",
            "failed": "失败",
            "skipped": "已跳过",
        }
        return m.get(str(raw or "pending").lower(), str(raw or "pending"))

    @staticmethod
    def _track_state(raw: str) -> str:
        s = str(raw or "pending").lower()
        if s == "done":
            return "done"
        if s == "running":
            return "running"
        if s == "failed":
            return "failed"
        if s == "skipped":
            return "skip"
        return "wait"

    def _timeline_nodes_from_tracks(
        self,
        parse_tracks: Dict[str, Any],
        audit_tracks: Dict[str, Any],
        job_status: str,
        entry: Dict[str, Any],
        rule_count: int,
        *,
        timings: Optional[Dict[str, Optional[float]]] = None,
    ) -> List[Dict[str, Any]]:
        pt = parse_tracks or {}
        at = audit_tracks or {}
        text_p = (pt.get("text") or {}).get("raw") or "pending"
        ann_p = (pt.get("annotations") or {}).get("raw") or "pending"
        text_a = (at.get("text") or {}).get("raw") or "pending"
        ann_a = (at.get("annotations") or {}).get("raw") or "pending"

        def _settled_ok(st: str) -> bool:
            return st in ("done", "skipped")

        def _settled(st: str) -> bool:
            return st in ("done", "skipped", "failed")

        parse_running = text_p == "running" or ann_p == "running"
        parse_failed = text_p == "failed" or ann_p == "failed"
        parse_done = (not parse_running) and _settled_ok(text_p) and _settled_ok(ann_p)
        audit_running = text_a == "running" or ann_a == "running"
        audit_failed = text_a == "failed" or ann_a == "failed"
        audit_done = (not audit_running) and _settled(text_a) and _settled(ann_a) and (
            text_a == "done" or ann_a == "done" or (text_a == "skipped" and ann_a == "skipped")
        )

        if parse_failed:
            parse_parent = "failed"
        elif parse_running:
            parse_parent = "running"
        elif parse_done:
            parse_parent = "done"
        elif job_status == "PARSING":
            parse_parent = "running"
        else:
            parse_parent = "wait"

        # 复用解析：两轨均已 done 且未真正跑解析 → 标题提示
        reuse = bool(entry.get("reuse_parse"))
        parse_title = "解析图纸"
        if parse_parent == "running":
            parse_title = "正在解析图纸…"
        elif reuse and parse_done:
            parse_title = "解析图纸（复用缓存）"

        nodes: List[Dict[str, Any]] = [
            {
                "id": "parse",
                "title": parse_title,
                "state": parse_parent,
                "children": [
                    {
                        "id": "parse_text",
                        "title": "文本区域解析",
                        "state": self._track_state(text_p),
                        "label": self._track_label(text_p),
                    },
                    {
                        "id": "parse_ann",
                        "title": "标注信息解析",
                        "state": self._track_state(ann_p),
                        "label": self._track_label(ann_p),
                    },
                ],
            }
        ]
        if parse_done:
            nodes.append({"id": "parse_done", "title": "解析完成", "state": "done"})

        if parse_done or job_status in {"AUDITING", "DONE"} or audit_running or audit_done:
            if audit_failed:
                audit_parent = "failed"
            elif audit_running or job_status == "AUDITING":
                audit_parent = "running"
            elif audit_done:
                audit_parent = "done"
            else:
                audit_parent = "wait"
            nodes.append(
                {
                    "id": "audit",
                    "title": f"正在执行规则审核（{rule_count} 条）…" if audit_parent == "running" else f"规则审核（{rule_count} 条）",
                    "state": audit_parent,
                    "children": [
                        {
                            "id": "audit_text",
                            "title": "文本轨审核",
                            "state": self._track_state(text_a),
                            "label": self._track_label(text_a),
                        },
                        {
                            "id": "audit_ann",
                            "title": "标注轨审核",
                            "state": self._track_state(ann_a),
                            "label": self._track_label(ann_a),
                        },
                    ],
                }
            )

        overall = str(entry.get("audit_overall") or "")
        if audit_done or overall or str(entry.get("status") or "") == "DONE":
            nodes.append(
                {
                    "id": "audit_result",
                    "title": f"审核结果：{overall or '完成'}",
                    "state": "done",
                    "emphasis_fail": overall == "FAIL",
                }
            )
        _inject_timeline_durations(nodes, timings or {})
        return nodes

    def _timeline_nodes_from_entry(
        self,
        entry: Dict[str, Any],
        rule_count: int,
        *,
        timings: Optional[Dict[str, Optional[float]]] = None,
        run_id: str = "",
    ) -> List[Dict[str, Any]]:
        st = str(entry.get("status") or "")
        overall = str(entry.get("audit_overall") or "")
        if st == "FAILED":
            return [
                {"id": "failed", "title": "处理失败", "state": "failed", "label": entry.get("error") or entry.get("failure_class") or ""},
            ]
        if st == "SKIPPED":
            return [
                {
                    "id": "skipped",
                    "title": "跳过（无字段真值 GT-E）",
                    "state": "skip",
                    "label": entry.get("error") or "",
                },
            ]
        if st == "DONE":
            parse_raw = {"text": "done", "annotations": "done"}
            audit_raw = {"text": "done", "annotations": "done"}
            # 从落盘 job 快照恢复真实跳过态，避免「仅文本规则」也显示标注成功
            job_ids = [str(x) for x in (entry.get("gateway_job_ids") or []) if x]
            jobs = self._jobs_meta_from_drawing(run_id, str(entry.get("drawing_id") or ""), job_ids) if run_id else []
            if jobs:
                ps = jobs[0].get("parse_status") or {}
                aus = jobs[0].get("audit_status") or {}
                if ps.get("text"):
                    parse_raw["text"] = str(ps.get("text"))
                if ps.get("annotations"):
                    parse_raw["annotations"] = str(ps.get("annotations"))
                if aus.get("text"):
                    audit_raw["text"] = str(aus.get("text"))
                if aus.get("annotations"):
                    audit_raw["annotations"] = str(aus.get("annotations"))
            elif entry.get("reuse_parse"):
                # 复用解析：解析轨视为已完成（具体跳过由规则决定，默认文本 done）
                parse_raw = {"text": "done", "annotations": "skipped"}
            return self._timeline_nodes_from_tracks(
                {"text": {"raw": parse_raw["text"]}, "annotations": {"raw": parse_raw["annotations"]}},
                {"text": {"raw": audit_raw["text"]}, "annotations": {"raw": audit_raw["annotations"]}},
                "DONE",
                entry,
                rule_count,
                timings=timings,
            )
        if st == "RUNNING":
            return [{"id": "running", "title": "处理中…", "state": "running"}]
        return [{"id": "pending", "title": "等待处理", "state": "wait"}]

    def _jobs_meta_from_drawing(
        self, run_id: str, drawing_id: str, job_ids: List[str]
    ) -> List[Dict[str, Any]]:
        """Run 完成后从 pred_report / meta 快照恢复 job 状态。"""
        root = self._root(run_id)
        pred_path = root / "drawings" / drawing_id / "pred_report.json"
        if pred_path.is_file():
            pred = json.loads(pred_path.read_text(encoding="utf-8"))
            meta = pred.get("jobs_meta") or []
            if meta:
                return meta
        jobs: List[Dict[str, Any]] = []
        for jid in job_ids:
            snap = root / "drawings" / drawing_id / "stages" / "meta" / f"{jid}_status.json"
            if snap.is_file():
                jobs.append(json.loads(snap.read_text(encoding="utf-8")))
            elif (root / "drawings" / drawing_id / "stages" / "gateway_job" / jid / "job.json").is_file():
                jobs.append(
                    json.loads(
                        (root / "drawings" / drawing_id / "stages" / "gateway_job" / jid / "job.json").read_text(
                            encoding="utf-8"
                        )
                    )
                )
        return jobs

    def resolve_dataset_parse_cache(
        self,
        dataset_id: str,
        *,
        source_run_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """扫描同数据集历史 Run，探测各图文本/标注解析是否可在 gateway 复用。

        默认优先取较新「全量解析」Run 中 DONE 图纸的 gateway_job_id；
        仅当源 job 仍存活且对应轨 parse_status=done 时标记可复用。

        ``source_run_id``：钉死只用该 Run 的解析（MVP「选择解析源」）；
        不传则自动挑选（全量解析优先于仅复用审核的 Run）。

        排除「真值/标注送审」Run 与 ``gt_e_injected`` 假解析（否则版面 pred 为空、
        结构化却拿 GT-E 当 pred 刷满 100%）。
        """
        ds = self.datasets.get_dataset(dataset_id)
        drawings = list(ds.get("drawings") or [])
        total = len(drawings)
        by_drawing: Dict[str, Any] = {}
        source_runs: List[Dict[str, str]] = []
        seen_src: set = set()
        pin = str(source_run_id or "").strip() or None

        def _is_gt_audit_run(man: Dict[str, Any]) -> bool:
            src = str(man.get("audit_source") or "pred").strip().lower()
            if src in {"gt_e", "gt_ann"}:
                return True
            name = str(man.get("name") or "")
            return ("真值送审" in name) or ("标注真值送审" in name)

        def _art_gt_injected(art: Any) -> bool:
            if not isinstance(art, dict):
                return False
            v = art.get("gt_e_injected")
            if v in (True, 1, "1", "true", "True", "yes", "YES"):
                return True
            return bool(art.get("gt_ann_injected"))

        def _local_has_layout(stages: Path) -> bool:
            layout = stages / "layout"
            if (layout / "layout_dets.json").is_file():
                return True
            if (layout / "coord_meta.json").is_file():
                return True
            # 兼容旧落盘：coord_meta 可能在 text_fields / text_coord
            for rel in (
                "text_fields/coord_meta.json",
                "text_coord/coord_meta.json",
                "layout/detections.json",
            ):
                if (stages / rel).is_file():
                    return True
            return False

        def _probe_run_drawing(
            rid: str,
            entry: Dict[str, Any],
            *,
            live_gateway: bool = True,
        ) -> Optional[Dict[str, Any]]:
            did = str(entry.get("drawing_id") or "")
            if not did:
                return None
            if str(entry.get("status") or "").upper() != "DONE":
                return None
            jids = [str(x) for x in (entry.get("gateway_job_ids") or []) if x]
            if not jids:
                return None
            stages = self.runs_dir / rid / "drawings" / did / "stages"
            local_layout = _local_has_layout(stages)
            local_text = (
                local_layout
                or (stages / "unified").is_dir()
                or (stages / "text_fields").is_dir()
            )
            local_ann = (stages / "symbols").is_dir()
            if not live_gateway:
                # 列表候选：只看本地落盘 + 有 job id，避免扫全历史时打爆 gateway
                if not (local_text or local_ann):
                    return None
                return {
                    "drawing_id": did,
                    "source_run_id": rid,
                    "gateway_job_ids": jids,
                    "text_ok": bool(local_text),
                    "ann_ok": bool(local_ann),
                    "local_text": local_text,
                    "local_ann": local_ann,
                    "local_layout": local_layout,
                }
            alive: List[str] = []
            text_ok = False
            ann_ok = False
            for jid in jids:
                try:
                    job = self.gateway.get_job(jid)
                except Exception:  # noqa: BLE001
                    continue
                drawing = job.get("drawing") if isinstance(job.get("drawing"), dict) else {}
                art = (drawing or {}).get("parse_artifacts") or {}
                if _art_gt_injected(art):
                    continue
                ps = job.get("parse_status") or {}
                has_drawing = job.get("drawing") is not None
                if not has_drawing and ps.get("text") != "done" and ps.get("annotations") != "done":
                    continue
                alive.append(jid)
                if ps.get("text") == "done":
                    text_ok = True
                if ps.get("annotations") == "done":
                    ann_ok = True
            if not alive:
                return None
            return {
                "drawing_id": did,
                "source_run_id": rid,
                "gateway_job_ids": alive,
                "text_ok": text_ok,
                "ann_ok": ann_ok,
                "local_text": local_text,
                "local_ann": local_ann,
                "local_layout": local_layout,
            }

        run_mans: List[Dict[str, Any]] = []
        for p in self.runs_dir.iterdir():
            if not p.is_dir() or p.name.startswith(".") or p.name.startswith("example_"):
                continue
            man = self._read_manifest(p)
            if not man or str(man.get("dataset_id") or "") != dataset_id:
                continue
            if str(man.get("status") or "").upper() not in {"DONE", "PARTIAL"}:
                continue
            if _is_gt_audit_run(man):
                continue
            run_mans.append(man)

        # 全量解析优先于「仅复用审核」的 Run；同级按 finished/created 新→旧
        run_mans.sort(
            key=lambda m: (
                0 if m.get("reuse_parse") else 1,
                str(m.get("finished_at") or m.get("created_at") or m.get("run_id") or ""),
            ),
            reverse=True,
        )

        # 可选解析源列表（供 UI 下拉）；轻量本地探测，不打 gateway
        parse_sources: List[Dict[str, Any]] = []
        for man in run_mans:
            rid = str(man.get("run_id") or "")
            if not rid:
                continue
            text_ok_n = 0
            ann_ok_n = 0
            usable_n = 0
            for entry in man.get("drawings") or []:
                probed = _probe_run_drawing(
                    rid, entry if isinstance(entry, dict) else {}, live_gateway=False
                )
                if not probed:
                    continue
                usable_n += 1
                if probed.get("text_ok"):
                    text_ok_n += 1
                if probed.get("ann_ok"):
                    ann_ok_n += 1
            if usable_n <= 0:
                continue
            model = _model_summary_for_list(man)
            parse_sources.append(
                {
                    "run_id": rid,
                    "name": str(man.get("name") or rid),
                    "reuse_parse": bool(man.get("reuse_parse")),
                    "is_full_parse": not bool(man.get("reuse_parse")),
                    "status": str(man.get("status") or ""),
                    "finished_at": str(man.get("finished_at") or ""),
                    "created_at": str(man.get("created_at") or ""),
                    "model": model,
                    "usable_drawings": usable_n,
                    "text_ok_drawings": text_ok_n,
                    "ann_ok_drawings": ann_ok_n,
                }
            )

        selected_source_run_id: Optional[str] = None
        if pin:
            pinned = next((m for m in run_mans if str(m.get("run_id") or "") == pin), None)
            if not pinned:
                raise ValueError(
                    f"指定的解析源 Run 不可用或不属于本数据集：{pin}"
                    "（须为同数据集 DONE/PARTIAL 且非真值送审）"
                )
            run_mans = [pinned]
            selected_source_run_id = pin
        elif parse_sources:
            # 与自动挑选一致：列表已按全量优先+时间排序，默认第一项
            selected_source_run_id = str(parse_sources[0].get("run_id") or "") or None

        for man in run_mans:
            rid = str(man.get("run_id") or "")
            rname = str(man.get("name") or rid)
            for entry in man.get("drawings") or []:
                did = str((entry or {}).get("drawing_id") or "") if isinstance(entry, dict) else ""
                if not did or did in by_drawing:
                    continue
                probed = _probe_run_drawing(
                    rid, entry if isinstance(entry, dict) else {}, live_gateway=True
                )
                if not probed:
                    continue
                probed["source_run_name"] = rname
                by_drawing[did] = probed
                if rid not in seen_src:
                    seen_src.add(rid)
                    source_runs.append({"run_id": rid, "name": rname})

        text_n = sum(1 for v in by_drawing.values() if v.get("text_ok"))
        ann_n = sum(1 for v in by_drawing.values() if v.get("ann_ok"))
        return {
            "dataset_id": dataset_id,
            "total_drawings": total,
            "text_cached": text_n,
            "annotation_cached": ann_n,
            "source_runs": source_runs[:5],
            "selected_source_run_id": selected_source_run_id,
            "parse_sources": parse_sources,
            "drawings": by_drawing,
            "reusable": text_n > 0 or ann_n > 0,
        }

    def create_run(
        self,
        *,
        dataset_id: str,
        package_ids: List[str],
        name: str = "",
        pages_override: Optional[str] = None,
        package_names: Optional[List[str]] = None,
        parse_tracks: Optional[List[str]] = None,
        reuse_parse: bool = False,
        parse_source_run_id: Optional[str] = None,
        audit_source: str = "pred",
    ) -> Dict[str, Any]:
        ds = self.datasets.get_dataset(dataset_id)
        drawings = ds.get("drawings") or []
        if not drawings:
            raise ValueError("数据集没有图纸，请先上传")
        rule_ids = self.gateway.resolve_package_rule_ids(package_ids)
        if not rule_ids:
            raise ValueError("规则包未解析到启用规则，请检查 :8080 规则包")
        src_mode = str(audit_source or "pred").strip().lower()
        if src_mode not in {"pred", "gt_e", "gt_ann"}:
            raise ValueError("audit_source 须为 pred / gt_e / gt_ann")
        pin_src = str(parse_source_run_id or "").strip() or None
        if src_mode == "gt_e":
            reuse_parse = False
            pin_src = None
            text_ids = self._text_rule_ids(rule_ids)
            if not text_ids:
                raise ValueError("真值送审需要文本类规则；当前规则包没有可用的文本规则")
            gt_e_n = 0
            ds_root = Path(ds["path"])
            for d in drawings:
                did = str(d.get("drawing_id") or "")
                flags = drawing_gt_flags(ds_root / "drawings" / did / "gt")
                if (flags.get("E") or {}).get("present"):
                    gt_e_n += 1
            if gt_e_n <= 0:
                raise ValueError("真值送审需要字段真值 GT-E；当前数据集没有已标 GT-E 的图纸")
            rule_ids = text_ids
        elif src_mode == "gt_ann":
            reuse_parse = False
            pin_src = None
            ann_ids = self._annotation_rule_ids(rule_ids)
            if not ann_ids:
                raise ValueError("标注真值送审需要标注类规则；当前规则包没有可用的标注规则")
            gt_ann_n = 0
            ds_root = Path(ds["path"])
            for d in drawings:
                did = str(d.get("drawing_id") or "")
                if has_annotation_parse_gt(ds_root / "drawings" / did / "gt"):
                    gt_ann_n += 1
            if gt_ann_n <= 0:
                raise ValueError(
                    "标注真值送审需要标注解析全量包（_annotation_parse）；当前数据集没有可送审图纸"
                )
            rule_ids = ann_ids
        tracks = _normalize_parse_tracks(parse_tracks)
        parse_cache: Dict[str, Any] = {}
        if reuse_parse:
            cache_info = self.resolve_dataset_parse_cache(
                dataset_id, source_run_id=pin_src
            )
            parse_cache = dict(cache_info.get("drawings") or {})
            if not parse_cache:
                raise ValueError(
                    "勾选了复用解析，但未找到可用的 gateway 解析缓存"
                    + (f"（源 Run={pin_src}）" if pin_src else "（源 job 可能已删除）")
                )
            # 记录实际钉死/自动选中的来源，便于溯源
            pin_src = str(cache_info.get("selected_source_run_id") or pin_src or "") or None
        pkg_label = "+".join(package_names or package_ids)[:48] or "pkgs"
        display_name = (name or "").strip() or f"{dataset_id}__{pkg_label}"
        if src_mode == "gt_e" and "真值送审" not in display_name:
            display_name = f"{display_name}__真值送审"
        if src_mode == "gt_ann" and "标注真值送审" not in display_name:
            display_name = f"{display_name}__标注真值送审"
        # 目录 id：可读前缀 + 时间戳，避免冲突
        run_id = _safe_id(f"{dataset_id}_{pkg_label}_{time.strftime('%m%d_%H%M')}")
        root = self.runs_dir / run_id
        if root.exists():
            run_id = f"{run_id}_{uuid.uuid4().hex[:4]}"
            root = self.runs_dir / run_id
        (root / "drawings").mkdir(parents=True)
        (root / "logs").mkdir(parents=True)
        if src_mode == "gt_e":
            parse_tracks_man = ["text"]
        elif src_mode == "gt_ann":
            parse_tracks_man = ["annotation"]
        else:
            parse_tracks_man = tracks
        man: Dict[str, Any] = {
            "run_id": run_id,
            "name": display_name,
            "dataset_id": dataset_id,
            "package_ids": list(package_ids),
            "package_names": list(package_names or package_ids),
            "rule_ids": rule_ids,
            "rules_hash": _rules_hash(rule_ids, list(package_ids)),
            "parse_tracks": parse_tracks_man,
            "reuse_parse": bool(reuse_parse),
            "parse_source_run_id": pin_src or "",
            "audit_source": src_mode,
            "parse_cache": parse_cache,
            "dataset_version": ds.get("version") or "",
            # 创建瞬间平台/模型快照，供报告与对比（不随后续改配置而变）
            "model": _model_snapshot_for_manifest(),
            "status": "PENDING",
            "created_at": _utc_now(),
            "updated_at": _utc_now(),
            "pages_override": pages_override,
            "progress": {"total": len(drawings), "done": 0, "failed": 0, "skipped": 0, "current": ""},
            "drawings": [],
            "error_message": "",
        }
        for d in drawings:
            man["drawings"].append(
                {
                    "drawing_id": d.get("drawing_id"),
                    "status": "PENDING",
                    "gateway_job_ids": [],
                    "error": "",
                    "failure_class": "",
                    "timing": {},
                    "audit_overall": "",
                    "reuse_parse": False,
                }
            )
        self._write_manifest(root, man)
        self._append_log(
            root,
            f"创建 run name={display_name} dataset={dataset_id} packages={package_ids} "
            f"rules={len(rule_ids)} parse_tracks={man.get('parse_tracks')} reuse_parse={reuse_parse} "
            f"parse_source_run_id={pin_src or '-'} "
            f"audit_source={src_mode} cache_drawings={len(parse_cache)} hash={man['rules_hash']} "
            f"provider={(man.get('model') or {}).get('provider_id')} "
            f"vlm={((man.get('model') or {}).get('vlm') or {}).get('model_name')}",
        )
        t = threading.Thread(target=self._execute, args=(run_id,), daemon=True, name=f"eval-run-{run_id}")
        with self._lock:
            self._threads[run_id] = t
        t.start()
        return man

    def rerun_run(
        self,
        run_id: str,
        *,
        name: str = "",
        reuse_parse: bool = True,
    ) -> Dict[str, Any]:
        """按原 Run 配置重跑，**覆盖**原 run_id 目录与 manifest（不新建 run）。

        reuse_parse=True（默认）：解析可用缓存则 clone 后只审；失败回退全量。
        """
        root = self._root(run_id)
        man = self._read_manifest(root)
        if not man:
            raise FileNotFoundError(run_id)
        dataset_id = str(man.get("dataset_id") or "")
        package_ids = list(man.get("package_ids") or [])
        if not dataset_id or not package_ids:
            raise ValueError("原 Run 缺少 dataset_id 或 package_ids，无法重跑")
        with self._lock:
            if run_id in self._threads and self._threads[run_id].is_alive():
                raise ValueError(f"Run {run_id} 正在执行中，请稍后再重跑")
        ds = self.datasets.get_dataset(dataset_id)
        drawings = ds.get("drawings") or []
        if not drawings:
            raise ValueError("数据集没有图纸")
        rule_ids = self.gateway.resolve_package_rule_ids(package_ids)
        if not rule_ids:
            raise ValueError("规则包未解析到启用规则")
        src_mode = str(man.get("audit_source") or "pred").strip().lower()
        if src_mode not in {"pred", "gt_e", "gt_ann"}:
            src_mode = "pred"
        if src_mode == "gt_e":
            reuse_parse = False
            text_ids = self._text_rule_ids(rule_ids)
            if text_ids:
                rule_ids = text_ids
        elif src_mode == "gt_ann":
            reuse_parse = False
            ann_ids = self._annotation_rule_ids(rule_ids)
            if ann_ids:
                rule_ids = ann_ids
        display_name = (name or "").strip() or str(man.get("name") or run_id)
        parse_cache: Dict[str, Any] = {}
        if reuse_parse:
            cache_info = self.resolve_dataset_parse_cache(dataset_id)
            parse_cache = dict(cache_info.get("drawings") or {})
            # 无缓存时不硬失败：执行阶段会自动回退全量解析
        if src_mode == "gt_e":
            parse_tracks_man = ["text"]
        elif src_mode == "gt_ann":
            parse_tracks_man = ["annotation"]
        else:
            parse_tracks_man = _normalize_parse_tracks(man.get("parse_tracks"))
        new_man: Dict[str, Any] = {
            "run_id": run_id,
            "name": display_name,
            "dataset_id": dataset_id,
            "package_ids": list(package_ids),
            "package_names": list(man.get("package_names") or package_ids),
            "rule_ids": rule_ids,
            "rules_hash": _rules_hash(rule_ids, list(package_ids)),
            "parse_tracks": parse_tracks_man,
            "reuse_parse": bool(reuse_parse),
            "audit_source": src_mode,
            "parse_cache": parse_cache,
            "dataset_version": ds.get("version") or "",
            # 重跑按当前生效配置重新快照（便于换平台后对比）
            "model": _model_snapshot_for_manifest(),
            "status": "PENDING",
            "created_at": _utc_now(),  # 重跑重置墙钟起点，避免沿用首次创建时间导致总耗时虚高
            "finished_at": "",
            "started_at": "",
            "updated_at": _utc_now(),
            "pages_override": man.get("pages_override"),
            "progress": {"total": len(drawings), "done": 0, "failed": 0, "skipped": 0, "current": ""},
            "drawings": [],
            "error_message": "",
        }
        for d in drawings:
            new_man["drawings"].append(
                {
                    "drawing_id": d.get("drawing_id"),
                    "status": "PENDING",
                    "gateway_job_ids": [],
                    "error": "",
                    "failure_class": "",
                    "timing": {},
                    "audit_overall": "",
                    "reuse_parse": False,
                }
            )
        # 仅清产物目录，保留 logs；manifest 先落盘再启动线程，避免中途失败丢 manifest
        drawings_dir = root / "drawings"
        if drawings_dir.is_dir():
            shutil.rmtree(drawings_dir)
        drawings_dir.mkdir(parents=True)
        (root / "logs").mkdir(parents=True, exist_ok=True)
        for extra in (root / "report.md",):
            if extra.is_file():
                extra.unlink()
        self._write_manifest(root, new_man)
        self._append_log(
            root,
            f"重跑 run name={display_name} dataset={dataset_id} packages={package_ids} "
            f"rules={len(rule_ids)} parse_tracks={new_man.get('parse_tracks')} "
            f"reuse_parse={reuse_parse} audit_source={src_mode} cache_drawings={len(parse_cache)} "
            f"hash={new_man['rules_hash']}",
        )
        t = threading.Thread(target=self._execute, args=(run_id,), daemon=True, name=f"eval-run-{run_id}")
        with self._lock:
            self._threads[run_id] = t
        t.start()
        return new_man

    def delete_run(self, run_id: str) -> None:
        root = self._root(run_id)
        if not root.exists():
            raise FileNotFoundError(run_id)
        shutil.rmtree(root)

    def rename_run(self, run_id: str, name: str) -> Dict[str, Any]:
        """重命名 Run 展示名（不改 run_id / 产物路径）。"""
        label = re.sub(r"\s+", " ", str(name or "").strip())[:160]
        if not label:
            raise ValueError("名称不能为空")
        root = self._root(run_id)
        with self._lock:
            man = self._read_manifest(root)
            if not man:
                raise FileNotFoundError(run_id)
            man["name"] = label
            self._write_manifest(root, man)
        return {
            "run_id": run_id,
            "name": label,
            "updated_at": man.get("updated_at"),
        }

    def purge_drawing(self, dataset_id: str, drawing_id: str) -> List[str]:
        """从属于该数据集的所有 Run 中抹除指定图纸目录与 manifest 条目。

        返回被改动的 run_id 列表。链路溯源读 Run 目录，抹除后即不可再打开该图溯源。
        """
        ds = str(dataset_id or "").strip()
        did = str(drawing_id or "").strip()
        if not ds or not did:
            return []
        touched: List[str] = []
        for meta in self.list_runs():
            rid = str(meta.get("run_id") or "")
            if not rid:
                continue
            if str(meta.get("dataset_id") or "") != ds:
                continue
            root = self._root(rid)
            man = self._read_manifest(root)
            if not isinstance(man, dict):
                continue
            dwg_dir = root / "drawings" / did
            drawings = list(man.get("drawings") or [])
            new_drawings = [d for d in drawings if str((d or {}).get("drawing_id") or "") != did]
            changed = len(new_drawings) != len(drawings) or dwg_dir.is_dir()
            if not changed:
                continue
            if dwg_dir.is_dir():
                shutil.rmtree(dwg_dir)
            man["drawings"] = new_drawings
            self._write_manifest(root, man)
            sum_path = root / "summary.json"
            if sum_path.is_file():
                try:
                    summ = json.loads(sum_path.read_text(encoding="utf-8"))
                except Exception:  # noqa: BLE001
                    summ = None
                if isinstance(summ, dict):
                    for key in ("drawings", "per_drawing", "items"):
                        arr = summ.get(key)
                        if isinstance(arr, list) and arr and isinstance(arr[0], dict):
                            summ[key] = [
                                x
                                for x in arr
                                if str(x.get("drawing_id") or x.get("id") or "") != did
                            ]
                    sum_path.write_text(
                        json.dumps(summ, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8",
                    )
            touched.append(rid)
        return touched

    def run_gtc_accuracy(self, run_id: str) -> Dict[str, Any]:
        """Run 全量 GT-C 正确率：跨图纸汇总文本规则级 + 标注实例级。

        口径与单图 audit stage 一致（无业务期望时默认 PASS）。
        """
        man = self.get_run(run_id)
        text_match = text_total = 0
        ann_match = ann_total = 0
        drawings_done = 0
        drawings_failed = 0
        for entry in man.get("drawings") or []:
            did = str(entry.get("drawing_id") or "")
            if str(entry.get("status") or "").upper() == "FAILED":
                drawings_failed += 1
                continue
            try:
                trace = self.drawing_trace(run_id, did)
            except Exception:  # noqa: BLE001
                drawings_failed += 1
                continue
            drawings_done += 1
            audit = next(
                (v for v in (trace.get("stage_views") or []) if v.get("id") == "audit"),
                {},
            )
            acc = ((audit.get("pred") or {}).get("accuracy") or {})
            t = acc.get("text") or {}
            a = acc.get("annotation") or {}
            text_match += int(t.get("match") or 0)
            text_total += int(t.get("total") or 0)
            ann_match += int(a.get("match") or 0)
            ann_total += int(a.get("total") or 0)

        def _block(m: int, n: int) -> Dict[str, Any]:
            return {
                "match": m,
                "total": n,
                "rate": round(m / n, 4) if n else None,
            }

        return {
            "run_id": run_id,
            "dataset_id": man.get("dataset_id"),
            "package_ids": man.get("package_ids") or [],
            "package_names": man.get("package_names") or [],
            "drawings_done": drawings_done,
            "drawings_failed": drawings_failed,
            "drawings_total": len(man.get("drawings") or []),
            "text": _block(text_match, text_total),
            "annotation": _block(ann_match, ann_total),
        }

    def run_metrics_summary(self, run_id: str) -> Dict[str, Any]:
        """Run 级 A/T/E/C 量化汇总（P0：单 Run）。

        - 无对应 GT 的图纸：不计入准确率分母，但仍出现在按图列表（coverage / 未计入）。
        - 版面检测（GT-A）：框级 IoU 匹配 → 查全/查准 + table 漏检（与语义标签 GT-T 真值不同）。
        - GT-E：行级 micro 为主（跨图累加 tp/fp/fn），附格子级/表头；五区拆分对齐单节点校验。
        - GT-T：实例级 exact / miss / wrong（跨图 micro）。
        - GT-C：与 audit 口径一致（仅有真值且送审 PASS/FAIL）。
        """
        man = self.get_run(run_id)
        ds_id = str(man.get("dataset_id") or "")
        root = self._root(run_id)
        area_keys = (
            "title_block",
            "bom",
            "revisions",
            "technical_requirements",
            "additional_block",
        )

        def _rate(m: int, n: int) -> Optional[float]:
            return round(m / n, 4) if n else None

        def _prf_block(tp: int, fp: int, fn: int) -> Dict[str, Any]:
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
                "precision": round(precision, 4) if precision is not None else None,
                "recall": round(recall, 4) if recall is not None else None,
                "f1": round(f1, 4) if f1 is not None else None,
            }

        drawings_out: List[Dict[str, Any]] = []
        drawings_failed = 0
        a_tp = a_fp = a_fn = 0
        a_table_tp = a_table_fn = 0
        a_with_gt = a_without_gt = 0
        t_exact = t_miss = t_wrong = t_scored = 0
        t_none_correct = t_partial = 0
        t_with_gt = t_without_gt = 0
        e_gt_rows: List[Dict[str, Any]] = []
        e_with_gt = e_without_gt = 0
        c_text_m = c_text_n = c_ann_m = c_ann_n = 0
        c_with_gt = c_without_gt = 0

        for entry in man.get("drawings") or []:
            did = str(entry.get("drawing_id") or "")
            st = str(entry.get("status") or "")
            empty_track = {"has_gt": False, "in_denom": False}
            if st.upper() == "FAILED":
                drawings_failed += 1
                drawings_out.append(
                    {
                        "drawing_id": did,
                        "status": st,
                        "error": "FAILED",
                        "gt_a": dict(empty_track),
                        "gt_t": dict(empty_track),
                        "gt_e": dict(empty_track),
                        "gt_c": dict(empty_track),
                    }
                )
                continue
            if st.upper() == "SKIPPED":
                drawings_out.append(
                    {
                        "drawing_id": did,
                        "status": st,
                        "error": entry.get("error") or "无字段真值 GT-E，未送审",
                        "gt_a": dict(empty_track),
                        "gt_t": dict(empty_track),
                        "gt_e": dict(empty_track),
                        "gt_c": dict(empty_track),
                    }
                )
                continue
            try:
                row = self._drawing_metrics_light(
                    drawing_id=did,
                    ds_id=ds_id,
                    root=root,
                    status=st,
                )
            except Exception as exc:  # noqa: BLE001
                drawings_failed += 1
                drawings_out.append(
                    {
                        "drawing_id": did,
                        "status": st,
                        "error": str(exc),
                        "gt_a": dict(empty_track),
                        "gt_t": dict(empty_track),
                        "gt_e": dict(empty_track),
                        "gt_c": dict(empty_track),
                    }
                )
                continue

            drawings_out.append(row)

            gt_a = row.get("gt_a") or {}
            if gt_a.get("has_gt"):
                a_with_gt += 1
                a_tp += int(gt_a.get("tp") or 0)
                a_fp += int(gt_a.get("fp") or 0)
                a_fn += int(gt_a.get("fn") or 0)
                a_table_tp += int(gt_a.get("table_tp") or 0)
                a_table_fn += int(gt_a.get("table_fn") or 0)
            else:
                a_without_gt += 1

            gt_t = row.get("gt_t") or {}
            if gt_t.get("has_gt"):
                t_with_gt += 1
                t_exact += int(gt_t.get("exact_n") or 0)
                t_miss += int(gt_t.get("miss_n") or 0)
                t_wrong += int(gt_t.get("wrong_n") or 0)
                t_none_correct += int(gt_t.get("none_correct_n") or 0)
                t_partial += int(gt_t.get("partial_n") or 0)
                t_scored += int(gt_t.get("scored_n") or 0)
            else:
                t_without_gt += 1

            gt_e = row.get("gt_e") or {}
            if gt_e.get("has_gt"):
                e_with_gt += 1
                e_gt_rows.append(
                    {
                        "has_gt": True,
                        "tp": int(gt_e.get("tp") or 0),
                        "fp": int(gt_e.get("fp") or 0),
                        "fn": int(gt_e.get("fn") or 0),
                        "wrong_n": int(gt_e.get("wrong_n") or 0),
                        "cell": gt_e.get("cell") if isinstance(gt_e.get("cell"), dict) else {},
                        "header": gt_e.get("header") if isinstance(gt_e.get("header"), dict) else {},
                        "by_area": gt_e.get("by_area") if isinstance(gt_e.get("by_area"), dict) else {},
                    }
                )
            else:
                e_without_gt += 1

            gt_c = row.get("gt_c") or {}
            if gt_c.get("has_gt"):
                c_with_gt += 1
                tx = gt_c.get("text") or {}
                an = gt_c.get("annotation") or {}
                c_text_m += int(tx.get("match") or 0)
                c_text_n += int(tx.get("total") or 0)
                c_ann_m += int(an.get("match") or 0)
                c_ann_n += int(an.get("total") or 0)
            else:
                c_without_gt += 1

        e_agg = _aggregate_fields_micro(e_gt_rows)
        e_by_area_out: Dict[str, Any] = {}
        for k in area_keys:
            flat = (e_agg.get("by_area") or {}).get(k) or {}
            if not isinstance(flat, dict):
                flat = {}
            # micro 别名保留，兼容旧前端；主字段与单节点校验同构
            e_by_area_out[k] = {
                **flat,
                "micro": {
                    "tp": int(flat.get("tp") or 0),
                    "fp": int(flat.get("fp") or 0),
                    "fn": int(flat.get("fn") or 0),
                    "precision": flat.get("precision"),
                    "recall": flat.get("recall"),
                    "f1": flat.get("f1"),
                },
            }

        a_micro = _prf_block(a_tp, a_fp, a_fn)
        a_table_n = a_table_tp + a_table_fn
        audit_source = str(man.get("audit_source") or "pred").strip().lower()
        drawings_skipped = sum(
            1
            for d in (man.get("drawings") or [])
            if str((d or {}).get("status") or "").upper() == "SKIPPED"
        )
        # pred vs GT-C 细分（缺/多/该跳过/错）：真值送审与普通推理 Run 都算。
        # 文本规则：顺带统计「图×规则」审核判断槽位（SKIP / 送审）。
        rule_ids_all = list(man.get("rule_ids") or [])
        text_ids = self._text_rule_ids(rule_ids_all)
        ann_ids = self._annotation_rule_ids(rule_ids_all)
        oracle_rows: List[Dict[str, Any]] = []
        slot_drawings = 0
        slot_pass = slot_fail = slot_skip = slot_no_result = 0
        text_id_set = {str(x) for x in text_ids}
        for entry in man.get("drawings") or []:
            if str(entry.get("status") or "").upper() != "DONE":
                continue
            did = str(entry.get("drawing_id") or "")
            pred_path = root / "drawings" / did / "pred_report.json"
            try:
                pred = json.loads(pred_path.read_text(encoding="utf-8")) if pred_path.is_file() else {}
            except Exception:  # noqa: BLE001
                pred = {}
            results = (pred or {}).get("results") or []
            if text_id_set:
                slot_drawings += 1
                by_rid: Dict[str, str] = {}
                for r in results if isinstance(results, list) else []:
                    if not isinstance(r, dict):
                        continue
                    rid = str(r.get("rule_id") or "")
                    if rid not in text_id_set:
                        continue
                    coerced = _coerce_legacy_skip_result(r)
                    by_rid[rid] = str(coerced.get("audit_status") or "").upper()
                for rid in text_ids:
                    st = by_rid.get(str(rid), "")
                    if st == "PASS":
                        slot_pass += 1
                    elif st == "FAIL":
                        slot_fail += 1
                    elif st == "SKIP":
                        slot_skip += 1
                    else:
                        slot_no_result += 1
            if audit_source == "gt_ann" or (not text_ids and ann_ids):
                gt_map: Dict[str, Any] = {}
                for rid in ann_ids:
                    gt_map[rid] = self.datasets.read_gt_c(ds_id, did, rid)
                oracle_rows.extend(
                    iter_oracle_annotation_rows(
                        drawing_id=did,
                        pred_results=results if isinstance(results, list) else [],
                        gt_c_by_rule=gt_map,
                        annotation_rule_ids=ann_ids,
                    )
                )
            else:
                gt_map = {}
                for rid in text_ids:
                    gt_map[rid] = self.datasets.read_gt_c(ds_id, did, rid)
                oracle_rows.extend(
                    iter_oracle_rule_rows(
                        drawing_id=did,
                        pred_results=results if isinstance(results, list) else [],
                        gt_c_by_rule=gt_map,
                        text_rule_ids=text_ids,
                    )
                )
        oracle_summary = summarize_oracle_rows(oracle_rows)
        if audit_source == "gt_e":
            oracle_note = (
                "文本真值送审：输入为字段真值 GT-E，评审核节点。"
                "分母=已标 GT-C 的文本规则。"
            )
            oracle_scope = "audit_node_text"
        elif audit_source == "gt_ann":
            oracle_note = (
                "标注真值送审：输入为标注解析全量包，评审核节点（实例级）。"
                "分母=已标 GT-C 的标注实例。"
            )
            oracle_scope = "audit_node_ann"
        else:
            oracle_note = (
                "推理 Run：链路审核结论 vs GT-C（含上游解析误差）。"
                "分母=已标 GT-C 的条目。"
            )
            oracle_scope = "pipeline_audit"
        oracle_block = {
            **oracle_summary,
            "note": oracle_note,
            "scope": oracle_scope,
            "rows": oracle_rows[:200],
        }

        audit_slots = None
        if text_ids and audit_source != "gt_ann":
            rules_n = len(text_ids)
            slots_n = slot_drawings * rules_n
            audited_n = slot_pass + slot_fail
            audit_slots = {
                "scope": "text_rules",
                "drawings_n": slot_drawings,
                "rules_n": rules_n,
                "slots_n": slots_n,
                "pass_n": slot_pass,
                "fail_n": slot_fail,
                "skip_n": slot_skip,
                "no_result_n": slot_no_result,
                "audited_n": audited_n,
                "skip_rate": _rate(slot_skip, slots_n),
                "audited_rate": _rate(audited_n, slots_n),
                "note": (
                    "文本规则：完成图数 × 规则数 = 审核判断槽位数；"
                    "每条结论为 PASS/FAIL（送审）或 SKIP（跳过送审）。"
                    "标注规则实例数不可预估，故不统计。"
                ),
            }

        return {
            "run_id": run_id,
            "dataset_id": ds_id,
            "package_ids": man.get("package_ids") or [],
            "package_names": man.get("package_names") or [],
            "status": man.get("status"),
            "name": man.get("name") or "",
            "audit_source": audit_source,
            "coverage": {
                "drawings_total": len(man.get("drawings") or []),
                "drawings_failed": drawings_failed,
                "drawings_skipped": drawings_skipped,
                "gt_a": {"with_gt": a_with_gt, "without_gt": a_without_gt},
                "gt_t": {"with_gt": t_with_gt, "without_gt": t_without_gt},
                "gt_e": {"with_gt": e_with_gt, "without_gt": e_without_gt},
                "gt_c": {"with_gt": c_with_gt, "without_gt": c_without_gt},
            },
            "gt_a": {
                "unit": "layout_box",
                "micro": a_micro,
                "table": {
                    "tp": a_table_tp,
                    "fn": a_table_fn,
                    "gt_n": a_table_n,
                    "miss_rate": _rate(a_table_fn, a_table_n),
                    "recall": _rate(a_table_tp, a_table_n),
                },
                "note": (
                    "对照版面真值(GT-A)：框级 IoU 匹配。"
                    "table 漏检=真值 table 框未被检出；与语义标签漏标（GT-T）不是同一套真值。"
                ),
            },
            "gt_t": {
                "unit": "instance",
                "micro": {
                    "exact_n": t_exact,
                    "miss_n": t_miss,
                    "wrong_n": t_wrong,
                    "none_correct_n": t_none_correct,
                    "partial_n": t_partial,
                    "scored_n": t_scored,
                    "exact_rate": _rate(t_exact, t_scored),
                    "miss_rate": _rate(t_miss, t_scored),
                    "wrong_rate": _rate(t_wrong, t_scored),
                    "none_correct_rate": _rate(t_none_correct, t_scored),
                    "partial_rate": _rate(t_partial, t_scored),
                },
                "note": (
                    "无打标真值的图不计入分母；"
                    "完全正确 / 完全没选对 / 少选或多选互斥；漏标/错标为粗类口径（可重叠）"
                ),
            },
            "gt_e": {
                "unit": "field_or_row",
                "micro": {
                    "tp": int(e_agg.get("tp") or 0),
                    "fp": int(e_agg.get("fp") or 0),
                    "fn": int(e_agg.get("fn") or 0),
                    "wrong_n": int(e_agg.get("wrong_n") or 0),
                    "precision": e_agg.get("precision"),
                    "recall": e_agg.get("recall"),
                    "f1": e_agg.get("f1"),
                    "cell": e_agg.get("cell") if isinstance(e_agg.get("cell"), dict) else {},
                    "header": e_agg.get("header") if isinstance(e_agg.get("header"), dict) else {},
                },
                "by_area": e_by_area_out,
                "drawings_with_gt_n": e_with_gt,
                "note": (
                    "全链路 pred vs 字段真值 GT-E；无字段真值的图不计入分母。"
                    "行级 micro 为主（跨图累加），附格子级 / 明细·变更表头；与单节点校验展示对齐（单节点为 GT-A 切片 oracle，数值不可直接混比）。"
                ),
            },
            "gt_c": {
                "text": {
                    "match": c_text_m,
                    "total": c_text_n,
                    "rate": _rate(c_text_m, c_text_n),
                },
                "annotation": {
                    "match": c_ann_m,
                    "total": c_ann_n,
                    "rate": _rate(c_ann_m, c_ann_n),
                },
                "note": "无 GT-C 的图/规则不计入分母；仅送审 PASS/FAIL。含上游误差（本列不是审核节点）。",
            },
            "gt_c_oracle": oracle_block,
            "audit_slots": audit_slots,
            "timing": self._run_timing_summary(man),
            "drawings": drawings_out,
        }

    def _run_timing_summary(self, man: Dict[str, Any]) -> Dict[str, Any]:
        """Run 全流程耗时摘要（P0：只报整次墙钟 + 是否复用解析）。"""
        lat = latency_from_manifest(man)
        drawings = man.get("drawings") or []
        total_n = len(drawings)
        reuse_n = sum(1 for d in drawings if isinstance(d, dict) and d.get("reuse_parse"))
        want_reuse = bool(man.get("reuse_parse"))
        audit_source = str(man.get("audit_source") or "pred").strip().lower()
        if audit_source == "gt_e":
            mode = "gt_e_audit"
            mode_zh = "文本真值送审：跳过自动解析，用人工标好的字段内容直接审核"
        elif audit_source == "gt_ann":
            mode = "gt_ann_audit"
            mode_zh = "标注真值送审：跳过自动解析，用人工标好的标注信息直接审核"
        elif total_n and reuse_n >= total_n:
            mode = "reuse_parse"
            mode_zh = "复用解析缓存，主要只跑了审核"
        elif reuse_n > 0:
            mode = "mixed"
            mode_zh = f"部分复用解析缓存（{reuse_n}/{total_n} 张），其余解析+审核都跑了"
        elif want_reuse:
            mode = "full_fallback"
            mode_zh = "本想复用解析缓存，但实际解析+审核都跑了"
        else:
            mode = "full"
            mode_zh = "解析流程和审核流程都跑了"

        run_total = lat.get("run_total_sec")
        active = (lat.get("active") or lat.get("wall_clock") or {})
        return {
            "run_total_sec": run_total,
            "drawings_active_sum_sec": (
                round(float(active["mean"]) * int(active["count"]), 1)
                if active.get("mean") is not None and active.get("count")
                else None
            ),
            "reuse_parse_requested": want_reuse,
            "reuse_parse_drawings": reuse_n,
            "drawings_total": total_n,
            "mode": mode,
            "mode_zh": mode_zh,
            "note": "run_total_sec=本实验从开始到结束的墙钟时间；与单图有效处理时间合计可能不同（含排队/并行）。",
        }

    def _drawing_metrics_light(
        self,
        *,
        drawing_id: str,
        ds_id: str,
        root: Path,
        status: str = "",
    ) -> Dict[str, Any]:
        """单图 T/E/C 轻量打分（不走完整 drawing_trace / 可视化）。"""
        stage_dir = root / "drawings" / drawing_id / "stages"
        pred_path = root / "drawings" / drawing_id / "pred_report.json"
        pred = json.loads(pred_path.read_text(encoding="utf-8")) if pred_path.is_file() else {}
        results = (pred or {}).get("results") or []

        coord_meta = self._load_json_from_stages(stage_dir, ["layout"], prefer=("coord_meta.json",))
        unified = self._load_json_from_stages(
            stage_dir, ["unified"], prefer=("unified_drawing.json",)
        )
        pred_fields = self._load_json_from_stages(
            stage_dir, ["text_fields", "unified"], prefer=("merged.json", "unified_drawing.json")
        )
        layout_size = _size_pair((coord_meta or {}).get("page_size") or {})
        base_image = self._find_stage_image(stage_dir) if stage_dir.is_dir() else None
        display_size = _image_wh(base_image) if base_image else (0.0, 0.0)
        if display_size[0] <= 0 or display_size[1] <= 0:
            display_size = layout_size if layout_size[0] > 0 else (1.0, 1.0)
        if layout_size[0] <= 0:
            layout_size = display_size
        page_size = {"width": display_size[0], "height": display_size[1]}

        text_areas = _resolve_pred_text_areas(
            unified if isinstance(unified, dict) else None,
            pred_fields if isinstance(pred_fields, dict) else None,
        )

        gt_a = self.datasets.read_gt_json(ds_id, drawing_id, "layout.json")
        gt_e = self.datasets.read_gt_json(ds_id, drawing_id, "text_fields.json")
        gt_table_tags = self.datasets.read_gt_json(ds_id, drawing_id, "table_tags.json")

        # —— GT-A 版面检测 ——
        layout_dets = self._load_layout_dets(stage_dir) if stage_dir.is_dir() else None
        pred_layout = _remap_rows_bbox(
            _layout_detection_items(layout_dets), layout_size, display_size
        )
        if not pred_layout:
            pred_layout = _remap_rows_bbox(
                _layout_region_items(coord_meta), layout_size, display_size
            )
        gt_layout_rows = _gt_labelme_rows(
            gt_a if isinstance(gt_a, dict) else None,
            target_size=display_size,
        )
        gt_a_out = _score_layout_detection(gt_layout_rows, pred_layout)

        # —— GT-T 语义标签 ——
        tag_pred = _remap_rows_bbox(_table_tag_items(coord_meta), layout_size, display_size)
        tag_gt_rows = build_table_tag_editor_rows(
            gt_a if isinstance(gt_a, dict) else None,
            saved_doc=gt_table_tags if isinstance(gt_table_tags, dict) else None,
            pred_tag_rows=tag_pred,
            target_size=display_size,
        )
        tag_gt_present = isinstance(gt_table_tags, dict) and bool(gt_table_tags.get("crops"))
        if tag_gt_present:
            tag_score = score_table_tags_from_editor_rows(tag_gt_rows, gt_source="saved")
            gt_t = {
                "has_gt": True,
                "in_denom": True,
                "exact_n": int(tag_score.get("exact_crop_n") or 0),
                "miss_n": int(tag_score.get("miss_crop_n") or 0),
                "wrong_n": int(tag_score.get("wrong_crop_n") or 0),
                "none_correct_n": int(tag_score.get("none_correct_n") or 0),
                "partial_n": int(tag_score.get("partial_n") or 0),
                "scored_n": int(tag_score.get("scored_crop_n") or 0),
                "exact_rate": tag_score.get("exact_crop_rate"),
                "miss_rate": tag_score.get("miss_rate"),
                "wrong_rate": tag_score.get("wrong_rate"),
                "none_correct_rate": tag_score.get("none_correct_rate"),
                "partial_rate": tag_score.get("partial_rate"),
            }
        else:
            gt_t = {"has_gt": False, "in_denom": False, "exclude_reason": "no_gt_t"}

        # —— GT-E（无已存 GT 不计分，不用 pred 预填当真值）——
        gt_e_norm = (
            normalize_gt_e_payload(gt_e, drawing_id=drawing_id)
            if isinstance(gt_e, dict)
            else None
        )
        pred_areas_obj = text_areas if isinstance(text_areas, dict) else {}
        if gt_e_norm is not None:
            fields_score = score_gt_e_areas(gt_e_norm, pred_areas_obj, gt_source="saved")
            by_area_slim: Dict[str, Any] = {}
            for k, b in (fields_score.get("by_area") or {}).items():
                if not isinstance(b, dict):
                    continue
                area_row: Dict[str, Any] = {
                    "tp": int(b.get("tp") or 0),
                    "fp": int(b.get("fp") or 0),
                    "fn": int(b.get("fn") or 0),
                    "precision": b.get("precision"),
                    "recall": b.get("recall"),
                    "f1": b.get("f1"),
                    "wrong_n": int(b.get("wrong_n") or 0),
                }
                cell_b = b.get("cell")
                if isinstance(cell_b, dict):
                    area_row["cell"] = {
                        "tp": int(cell_b.get("tp") or 0),
                        "fp": int(cell_b.get("fp") or 0),
                        "fn": int(cell_b.get("fn") or 0),
                        "precision": cell_b.get("precision"),
                        "recall": cell_b.get("recall"),
                        "f1": cell_b.get("f1"),
                        "unit": cell_b.get("unit") or "cell",
                    }
                hdr_b = b.get("header")
                if isinstance(hdr_b, dict):
                    area_row["header"] = {
                        "tp": int(hdr_b.get("tp") or 0),
                        "fp": int(hdr_b.get("fp") or 0),
                        "fn": int(hdr_b.get("fn") or 0),
                        "precision": hdr_b.get("precision"),
                        "recall": hdr_b.get("recall"),
                        "f1": hdr_b.get("f1"),
                        "unit": hdr_b.get("unit") or "header_name",
                    }
                by_area_slim[str(k)] = area_row
            cell_top = fields_score.get("cell") if isinstance(fields_score.get("cell"), dict) else {}
            hdr_top = fields_score.get("header") if isinstance(fields_score.get("header"), dict) else {}
            gt_e_out = {
                "has_gt": True,
                "in_denom": True,
                "tp": int(fields_score.get("tp") or 0),
                "fp": int(fields_score.get("fp") or 0),
                "fn": int(fields_score.get("fn") or 0),
                "precision": fields_score.get("precision"),
                "recall": fields_score.get("recall"),
                "f1": fields_score.get("f1"),
                "wrong_n": int(fields_score.get("wrong_n") or 0),
                "by_area": by_area_slim,
                "cell": {
                    "tp": int(cell_top.get("tp") or 0),
                    "fp": int(cell_top.get("fp") or 0),
                    "fn": int(cell_top.get("fn") or 0),
                    "precision": cell_top.get("precision"),
                    "recall": cell_top.get("recall"),
                    "f1": cell_top.get("f1"),
                    "unit": cell_top.get("unit") or "cell",
                },
                "header": {
                    "tp": int(hdr_top.get("tp") or 0),
                    "fp": int(hdr_top.get("fp") or 0),
                    "fn": int(hdr_top.get("fn") or 0),
                    "precision": hdr_top.get("precision"),
                    "recall": hdr_top.get("recall"),
                    "f1": hdr_top.get("f1"),
                    "unit": hdr_top.get("unit") or "header_name",
                },
            }
        else:
            gt_e_out = {"has_gt": False, "in_denom": False, "exclude_reason": "no_gt_e"}

        # —— GT-C ——
        gt_map: Dict[str, Any] = {}
        for r in results:
            if not isinstance(r, dict):
                continue
            rid = str(r.get("rule_id") or "")
            if rid:
                gt_map[rid] = self.datasets.read_gt_c(ds_id, drawing_id, rid)
        audit_view = _build_audit_stage(
            results,
            gt_map,
            page_size,
            {},
            image_asset="",
            coord_meta=coord_meta if isinstance(coord_meta, dict) else None,
            text_areas=pred_areas_obj or None,
        )
        acc = ((audit_view.get("pred") or {}).get("accuracy") or {})
        text_acc = acc.get("text") or {}
        ann_acc = acc.get("annotation") or {}
        has_any_gt_c = any(bool(v) for v in gt_map.values())
        if has_any_gt_c:
            gt_c_out = {
                "has_gt": True,
                "in_denom": True,
                "text": {
                    "match": int(text_acc.get("match") or 0),
                    "total": int(text_acc.get("total") or 0),
                    "rate": text_acc.get("rate"),
                },
                "annotation": {
                    "match": int(ann_acc.get("match") or 0),
                    "total": int(ann_acc.get("total") or 0),
                    "rate": ann_acc.get("rate"),
                },
            }
        else:
            gt_c_out = {"has_gt": False, "in_denom": False, "exclude_reason": "no_gt_c"}

        return {
            "drawing_id": drawing_id,
            "status": status,
            "gt_a": gt_a_out,
            "gt_t": gt_t,
            "gt_e": gt_e_out,
            "gt_c": gt_c_out,
        }

    def gtc_review_board(self, run_id: str) -> Dict[str, Any]:
        """GT-C 收集板：供溯源图纸筛选（轻量，不走完整 drawing_trace）。

        仅读每图 pred_report.json + 数据集 GT-C。
        track：text / annotation（按 rule_type，避免标注 PASS 无明细时被算成文本）。
        粒度：文本=图×规则；标注有 item_details 时=图×实例×规则，否则=图×规则（仍标 annotation）。
        state=match/mismatch 仅在有真值时成立（推理成功前提是已有真值）。
        """
        man = self.get_run(run_id)
        dataset_id = str(man.get("dataset_id") or "")
        root = self._root(run_id)
        rows: List[Dict[str, Any]] = []
        pending = matched = mismatch = 0
        for entry in man.get("drawings") or []:
            did = str(entry.get("drawing_id") or "")
            drawing_status = entry.get("status")
            pred_path = root / "drawings" / did / "pred_report.json"
            try:
                pred = (
                    json.loads(pred_path.read_text(encoding="utf-8"))
                    if pred_path.is_file()
                    else {}
                )
            except Exception as exc:  # noqa: BLE001
                rows.append(
                    {
                        "drawing_id": did,
                        "rule_id": "",
                        "error": str(exc),
                        "status": drawing_status,
                    }
                )
                continue
            results = pred.get("results") or []
            if not results and man.get("rule_ids"):
                for rid in man.get("rule_ids") or []:
                    gt = self.datasets.read_gt_c(dataset_id, did, str(rid))
                    gt_pending = bool((gt or {}).get("pending_review")) if gt else False
                    rows.append(
                        {
                            "drawing_id": did,
                            "rule_id": rid,
                            "rule_name": "",
                            "track": "text",
                            "granularity": "rule",
                            "pred": "",
                            "expected": (gt or {}).get("expected_status") or "",
                            "has_gt": bool(gt) and not gt_pending,
                            "has_gt_file": bool(gt),
                            "pending_review": gt_pending,
                            "drawing_status": drawing_status,
                            "state": "pending_review" if gt_pending else "no_pred",
                        }
                    )
                    pending += 1
                continue
            for r0 in results:
                if not isinstance(r0, dict):
                    continue
                r = _coerce_legacy_skip_result(r0)
                rid = str(r.get("rule_id") or "")
                rule_name = r.get("rule_name") or ""
                rule_type = str(r.get("rule_type") or "")
                is_ann = "ANNOTATION" in rule_type.upper()
                track = "annotation" if is_ann else "text"
                gt = self.datasets.read_gt_c(dataset_id, did, rid) or {}
                gt_instances = [
                    x for x in (gt.get("per_annotation") or []) if isinstance(x, dict)
                ]
                rule_pending = bool(gt.get("pending_review")) if gt else False

                raw_items: List[Dict[str, Any]] = []
                if is_ann and r.get("item_details"):
                    for item in r.get("item_details") or []:
                        if isinstance(item, dict):
                            raw_items.append(item)
                elif is_ann and r.get("issue_list"):
                    for issue in r.get("issue_list") or []:
                        if isinstance(issue, dict):
                            raw_items.append({**issue, "item_status": issue.get("item_status") or "FAIL"})

                if is_ann and raw_items:
                    for item in raw_items:
                        aid = str(item.get("annotation_id") or "")
                        boxes_src = item.get("box_regions") or (
                            [item.get("box_page_norm")] if item.get("box_page_norm") else []
                        )
                        bbox0 = None
                        if boxes_src:
                            b0 = boxes_src[0]
                            if isinstance(b0, (list, tuple)) and len(b0) >= 4:
                                bbox0 = [float(x) for x in b0[:4]]
                        if not bbox0:
                            bb = item.get("bbox") or item.get("box_page")
                            if isinstance(bb, (list, tuple)) and len(bb) >= 4:
                                bbox0 = [float(x) for x in bb[:4]]
                        gt_hit = _match_gt_instance(
                            gt_instances, annotation_id=aid, bbox=bbox0
                        )
                        # 多实例：只信实例自身 pending_review（规则级 true 只表示「仍有待定」）
                        if gt_hit:
                            inst_pending = bool(gt_hit.get("pending_review"))
                        elif rule_pending and not gt_instances:
                            inst_pending = True
                        else:
                            inst_pending = False
                        has_gt_file = bool(gt_hit)
                        has_gt = has_gt_file and not inst_pending
                        item_st = str(
                            item.get("item_status") or item.get("status") or ""
                        ).upper()
                        gt_exp = (
                            str((gt_hit or {}).get("expected") or "").upper()
                            if gt_hit
                            else ""
                        )
                        if inst_pending:
                            state = "pending_review"
                            pending += 1
                        elif not has_gt:
                            state = "need_gt"
                            pending += 1
                        elif item_st == gt_exp and gt_exp in GT_C_STATUSES:
                            state = "match"
                            matched += 1
                        else:
                            state = "mismatch"
                            mismatch += 1
                        rows.append(
                            {
                                "drawing_id": did,
                                "rule_id": rid,
                                "rule_name": rule_name,
                                "track": "annotation",
                                "granularity": "instance",
                                "annotation_id": aid,
                                "bbox": bbox0,
                                "pred": item_st,
                                "expected": gt_exp,
                                "has_gt": has_gt,
                                "has_gt_file": has_gt_file,
                                "pending_review": inst_pending,
                                "drawing_status": drawing_status,
                                "state": state,
                            }
                        )
                else:
                    # 标注 PASS 常无 item_details：仍按 annotation 轨计，勿落入「文本」
                    has_gt_file = bool(gt)
                    has_gt = has_gt_file and not rule_pending
                    pred_st = str(r.get("audit_status") or "").upper()
                    exp = str((gt or {}).get("expected_status") or "").upper() if has_gt_file else ""
                    if rule_pending:
                        state = "pending_review"
                        pending += 1
                    elif not has_gt:
                        state = "need_gt"
                        pending += 1
                    elif exp == pred_st and exp in GT_C_STATUSES:
                        state = "match"
                        matched += 1
                    else:
                        state = "mismatch"
                        mismatch += 1
                    rows.append(
                        {
                            "drawing_id": did,
                            "rule_id": rid,
                            "rule_name": rule_name,
                            "track": track,
                            "granularity": "rule",
                            "pred": pred_st,
                            "expected": exp,
                            "has_gt": has_gt,
                            "has_gt_file": has_gt_file,
                            "pending_review": rule_pending,
                            "drawing_status": drawing_status,
                            "state": state,
                            "issue_count": len(r.get("issue_list") or []),
                        }
                    )
        return {
            "run_id": run_id,
            "name": man.get("name"),
            "dataset_id": dataset_id,
            "package_ids": man.get("package_ids") or [],
            "package_names": man.get("package_names") or [],
            "summary": {
                "pending": pending,
                "match": matched,
                "mismatch": mismatch,
                "rows": len(rows),
            },
            "rows": rows,
        }

    def resolve_trace_asset(self, run_id: str, drawing_id: str, rel_path: str) -> Path:
        """溯源页静态资源（须位于 stages/ 下）。"""
        base = (self._root(run_id) / "drawings" / drawing_id / "stages").resolve()
        target = (base / rel_path).resolve()
        if not str(target).startswith(str(base)):
            raise PermissionError("非法路径")
        if not target.is_file():
            raise FileNotFoundError(rel_path)
        return target

    def drawing_trace(self, run_id: str, drawing_id: str) -> Dict[str, Any]:
        root = self._root(run_id)
        man = self._read_manifest(root)
        if not man:
            raise FileNotFoundError(run_id)
        entry = next((d for d in man.get("drawings") or [] if d.get("drawing_id") == drawing_id), None)
        if not entry:
            raise FileNotFoundError(drawing_id)
        stage_dir = root / "drawings" / drawing_id / "stages"
        stages: Dict[str, Any] = {}
        if stage_dir.is_dir():
            for sub in sorted(stage_dir.iterdir()):
                if not sub.is_dir():
                    continue
                files = [str(p.relative_to(sub)) for p in sorted(sub.rglob("*")) if p.is_file()]
                stages[sub.name] = {"path": str(sub), "files": files[:200]}

        pred_path = root / "drawings" / drawing_id / "pred_report.json"
        pred = json.loads(pred_path.read_text(encoding="utf-8")) if pred_path.is_file() else None
        results = (pred or {}).get("results") or []

        ds_id = str(man.get("dataset_id") or "")
        gt_map: Dict[str, Any] = {}
        for r in results:
            rid = str(r.get("rule_id") or "")
            if rid:
                gt_map[rid] = self.datasets.read_gt_c(ds_id, drawing_id, rid)

        coord_meta = self._load_json_from_stages(stage_dir, ["layout"], prefer=("coord_meta.json",))
        layout_dets = self._load_layout_dets(stage_dir)
        unified = self._load_json_from_stages(
            stage_dir, ["unified"], prefer=("unified_drawing.json",)
        )
        pred_fields = self._load_json_from_stages(
            stage_dir, ["text_fields", "unified"], prefer=("merged.json", "unified_drawing.json")
        )
        yolo_dets = self._load_json_from_stages(
            stage_dir, ["symbols"], prefer=("yolo_dets.json", "page_001of001_yolo_dets.json")
        )

        gt_a = self.datasets.read_gt_json(ds_id, drawing_id, "layout.json")
        gt_b = self.datasets.read_gt_json(ds_id, drawing_id, "annotations.json")
        gt_d = self.datasets.read_gt_json(ds_id, drawing_id, "text_ocr.json")
        gt_e = self.datasets.read_gt_json(ds_id, drawing_id, "text_fields.json")
        gt_f = self.datasets.read_gt_json(ds_id, drawing_id, "annotation_ocr.json")
        gt_g = self.datasets.read_gt_json(ds_id, drawing_id, "annotation_vlm.json")
        gt_table_tags = self.datasets.read_gt_json(ds_id, drawing_id, "table_tags.json")
        ocr_regions_doc = self.datasets.read_gt_json(ds_id, drawing_id, "ocr_regions.json")
        instances_doc = self.datasets.read_gt_json(ds_id, drawing_id, "instances.json")
        if not isinstance(instances_doc, dict) and isinstance(gt_b, dict):
            instances_doc = self.datasets.refresh_instances_json(ds_id, drawing_id)

        base_image = self._find_stage_image(stage_dir)
        image_asset = ""
        layout_size = _size_pair((coord_meta or {}).get("page_size") or {})
        display_size = (0.0, 0.0)
        if base_image:
            image_asset = str(base_image.relative_to(stage_dir))
            display_size = _image_wh(base_image)
        # 可视化必须以展示图像素为坐标系；layout/OCR 常在另一渲染分辨率（如 3879）下
        if display_size[0] <= 0 or display_size[1] <= 0:
            display_size = layout_size if layout_size[0] > 0 else (1.0, 1.0)
        page_size = {"width": display_size[0], "height": display_size[1]}
        if layout_size[0] <= 0:
            layout_size = display_size

        annotations = (unified or {}).get("annotations") if isinstance(unified, dict) else None
        text_areas = _resolve_pred_text_areas(
            unified if isinstance(unified, dict) else None,
            pred_fields if isinstance(pred_fields, dict) else None,
        )

        rule_prompts: Dict[str, str] = self._cached_rule_prompts()

        layout_pred = _merge_layout_pred_rows(coord_meta, layout_dets, layout_size, display_size)
        tag_pred = _remap_rows_bbox(_table_tag_items(coord_meta), layout_size, display_size)
        # 打标真值编辑：宇宙=GT-A；预填=pred tags
        tag_gt_rows = build_table_tag_editor_rows(
            gt_a if isinstance(gt_a, dict) else None,
            saved_doc=gt_table_tags if isinstance(gt_table_tags, dict) else None,
            pred_tag_rows=tag_pred,
            target_size=display_size,
        )
        tag_gt_present = isinstance(gt_table_tags, dict) and bool(gt_table_tags.get("crops"))
        tag_score = score_table_tags_from_editor_rows(
            tag_gt_rows,
            gt_source="saved" if tag_gt_present else "prefill_pred",
        )
        gt_e_norm = (
            normalize_gt_e_payload(gt_e, drawing_id=drawing_id)
            if isinstance(gt_e, dict)
            else None
        )
        pred_areas_obj = text_areas if isinstance(text_areas, dict) else {}
        # 无已存 GT-E：用推理作临时真值 → 与 pred 对照满分；有 GT 则对照已存
        effective_gt_e = gt_e_norm if gt_e_norm is not None else pred_areas_obj
        fields_score = score_gt_e_areas(
            effective_gt_e,
            pred_areas_obj,
            gt_source="saved" if gt_e_norm is not None else "prefill_pred",
        )
        ocr_pred = _remap_rows_bbox(_ocr_line_items(coord_meta), layout_size, display_size)
        field_pred = _remap_rows_bbox(_text_field_rows(text_areas, coord_meta), layout_size, display_size)
        # 演示：other 表裁片挂到技术要求列表底部（不改 pred_areas / 打分 / 对外 API）
        other_tech_crops = _remap_rows_bbox(
            _other_as_tech_crop_rows(coord_meta, stage_dir),
            layout_size,
            display_size,
        )
        if other_tech_crops:
            field_pred = list(field_pred) + list(other_tech_crops)
        # 与 :8080 一致：OCR 可识别 → 标注区 OCR；符号/检测类 → 目标检测
        ann_ocr_raw = _annotation_rows(annotations, source_filter="OCR")
        ann_yolo_raw = _annotation_rows(annotations, source_filter="YOLO")
        ann_ocr_space = _infer_bbox_space(ann_ocr_raw, display_size, layout_size)
        ann_yolo_space = _infer_bbox_space(ann_yolo_raw, display_size, layout_size)
        ann_ocr_pred = _remap_rows_bbox(ann_ocr_raw, ann_ocr_space, display_size)
        ann_yolo_pred = _remap_rows_bbox(ann_yolo_raw, ann_yolo_space, display_size)
        # GT-G 推理侧只展示检测类（YOLO），与 GT-B 宇宙对齐；OCR 行见「标注区 OCR」
        ann_vlm_raw = _annotation_rows(annotations, with_vlm=True, source_filter="YOLO")
        ann_vlm_space = _infer_bbox_space(ann_vlm_raw, display_size, layout_size)
        ann_vlm_pred = _remap_rows_bbox(ann_vlm_raw, ann_vlm_space, display_size)
        layout_gt = _gt_labelme_rows(gt_a, target_size=display_size)
        symbols_gt = _gt_labelme_rows(gt_b, target_size=display_size)
        ocr_gt = _remap_rows_bbox(_gt_text_ocr_rows(gt_d), layout_size, display_size)
        fields_gt = _remap_rows_bbox(_gt_text_field_rows(gt_e), layout_size, display_size)
        ann_ocr_gt = _gt_annotation_rows(gt_f, target_size=display_size)
        gt_f_source = "annotation_ocr"
        # 上传的是 OCR 区检（_ocr_det → ocr_regions）时，在 GT-F 真值页回显
        if not ann_ocr_gt and ocr_regions_doc is not None:
            iw0 = float((instances_doc or {}).get("image_width") or (gt_b or {}).get("imageWidth") or 0) if isinstance(instances_doc or gt_b, dict) else 0.0
            ih0 = float((instances_doc or {}).get("image_height") or (gt_b or {}).get("imageHeight") or 0) if isinstance(instances_doc or gt_b, dict) else 0.0
            if isinstance(gt_b, dict):
                iw0 = float(gt_b.get("imageWidth") or iw0 or 0)
                ih0 = float(gt_b.get("imageHeight") or ih0 or 0)
            ann_ocr_gt = _gt_ocr_region_rows(
                ocr_regions_doc,
                image_size=(iw0, ih0) if iw0 > 0 else None,
                target_size=display_size,
            )
            gt_f_source = "ocr_regions" if ann_ocr_gt else gt_f_source
        gt_f_present = gt_f is not None or bool(ann_ocr_gt)
        ann_vlm_gt = _gt_annotation_rows(gt_g, target_size=display_size)
        # GT-G 编辑宇宙 = instances（缩放到展示图坐标，便于与 pred IoU 预填 / overlay）
        inst_for_editor: Dict[str, Any] = (
            dict(instances_doc) if isinstance(instances_doc, dict) else {"annotations": []}
        )
        iw = float(inst_for_editor.get("image_width") or 0)
        ih = float(inst_for_editor.get("image_height") or 0)
        if iw > 0 and ih > 0 and (display_size[0] > 0):
            scaled_anns = []
            for a in inst_for_editor.get("annotations") or []:
                if not isinstance(a, dict):
                    continue
                aa = dict(a)
                aa["bbox"] = _scale_bbox(aa.get("bbox"), (iw, ih), display_size)
                scaled_anns.append(aa)
            inst_for_editor = {**inst_for_editor, "annotations": scaled_anns}
        gt_g_editor_rows = build_gt_g_editor_rows(
            inst_for_editor,
            ann_vlm_pred if ann_vlm_pred else (annotations if isinstance(annotations, list) else []),
        )
        # overlay 用编辑行 bbox（与展示图同坐标空间）
        gt_g_overlay_rows = [
            {
                "id": r.get("gt_ann_id") or r.get("id"),
                "label": r.get("feature_zh") or r.get("class_zh") or r.get("label"),
                "bbox": r.get("bbox"),
                "kind": "annotation",
            }
            for r in gt_g_editor_rows
            if r.get("bbox")
        ]
        gt_g_is_present = gt_g_present(
            instances_doc if isinstance(instances_doc, dict) else None,
            gt_g,
        )

        # 审核定位框使用已缩放到展示图的标注行
        ann_for_audit = []
        for row in ann_ocr_pred + ann_yolo_pred:
            ann_for_audit.append(
                {
                    "annotation_id": row.get("id"),
                    "bbox": row.get("bbox"),
                    "content": row.get("content"),
                    "class_name": row.get("class_name"),
                    "attributes_zh": row.get("attributes_zh"),
                    "attribute_ids": row.get("attribute_ids") or [],
                }
            )
        audit_view = _build_audit_stage(
            results,
            gt_map,
            page_size,
            rule_prompts,
            image_asset=image_asset,
            coord_meta=coord_meta,
            annotations=ann_for_audit,
            text_areas=text_areas if isinstance(text_areas, dict) else None,
        )
        if pred:
            audit_view["pred"]["overall_status"] = pred.get("overall_status") or ""

        stage_views = [
            {
                "id": "layout",
                "title": "版面检测",
                "gt_key": "A",
                "panel": "regions",
                "accept_pred": False,
                "image_asset": image_asset,
                "page_size": page_size,
                "overlay": {"items": _rows_to_overlay(layout_pred)},
                "gt_overlay": {"items": _rows_to_overlay(layout_gt)},
                "pred_rows": layout_pred,
                "gt_rows": layout_gt,
                "gt_data": gt_a,
                "gt_present": gt_a is not None,
            },
            {
                "id": "table_tags",
                "title": "table 分类打标",
                "gt_key": "T",
                "panel": "tag_table",
                "gt_panel": "tag_gt_editor",
                "accept_pred": False,
                "image_asset": image_asset,
                "page_size": page_size,
                "overlay": {"items": _rows_to_overlay(tag_pred)},
                "gt_overlay": {"items": _rows_to_overlay(tag_gt_rows)},
                "pred_rows": tag_pred,
                "gt_rows": tag_gt_rows,
                "gt_data": gt_table_tags,
                "gt_present": tag_gt_present,
                "tag_options": TABLE_TAG_OPTIONS,
                "gt_hint": "评估范围=版面检测真值(GT-A)的表格/注记区域；明细组互斥；变更一律变更栏（空表头也算）。注记固定技术要求。无 GT-A 时无法录入。",
                "score": tag_score,
            },
            {
                "id": "text_ocr",
                "title": "文本区 OCR",
                "gt_key": "D",
                "panel": "ocr_lines",
                "accept_pred": False,
                "image_asset": image_asset,
                "page_size": page_size,
                "overlay": {"items": _rows_to_overlay(ocr_pred)},
                "gt_overlay": {"items": _rows_to_overlay(ocr_gt)},
                "pred_rows": ocr_pred,
                "gt_rows": ocr_gt,
                "gt_data": gt_d,
                "gt_present": gt_d is not None,
            },
            {
                "id": "text_fields",
                "title": "文本区字段结构化",
                "gt_key": "E",
                "panel": "fields_table",
                "gt_panel": "fields_gt_editor",
                "accept_pred": True,
                "image_asset": image_asset,
                "page_size": page_size,
                "overlay": {"items": _rows_to_overlay(field_pred)},
                "gt_overlay": {"items": _rows_to_overlay(fields_gt)},
                "pred_rows": field_pred,
                "gt_rows": fields_gt,
                "gt_data": gt_e,
                # 真值页表单预填：无 GT 时用 pred 四块；有 GT 时可一键「用推理覆盖」
                "pred_areas": text_areas if isinstance(text_areas, dict) else {},
                "gt_present": gt_e is not None,
                "gt_hint": "无真值时默认带入推理结果，可增删改后保存；有真值时可按块用推理覆盖。",
                "score": fields_score,
            },
            {
                "id": "ann_ocr",
                "title": "标注区 OCR",
                "gt_key": "F",
                "panel": "ann_ocr_table",
                "accept_pred": True,
                "image_asset": image_asset,
                "page_size": page_size,
                "overlay": {"items": _rows_to_overlay(ann_ocr_pred)},
                "gt_overlay": {"items": _rows_to_overlay(ann_ocr_gt)},
                "pred_rows": ann_ocr_pred,
                "gt_rows": ann_ocr_gt,
                "gt_data": gt_f if gt_f is not None else ocr_regions_doc,
                "gt_present": gt_f_present,
                "gt_source_hint": gt_f_source,
            },
            {
                "id": "symbols",
                "title": "标注目标检测",
                "gt_key": "B",
                "panel": "ann_detect_table",
                "accept_pred": False,
                "image_asset": image_asset,
                "page_size": page_size,
                "overlay": {"items": _rows_to_overlay(ann_yolo_pred)},
                "gt_overlay": {"items": _rows_to_overlay(symbols_gt)},
                "pred_rows": ann_yolo_pred,
                "gt_rows": symbols_gt,
                "gt_data": gt_b,
                "gt_present": gt_b is not None,
            },
            {
                "id": "ann_vlm",
                "title": "标注 VLM 参数",
                "gt_key": "G",
                "panel": "vlm_table",
                "gt_panel": "vlm_gt_editor",
                "accept_pred": False,
                "image_asset": image_asset,
                "page_size": page_size,
                "overlay": {"items": _rows_to_overlay(ann_vlm_pred)},
                "gt_overlay": {"items": _rows_to_overlay(gt_g_overlay_rows or ann_vlm_gt)},
                "pred_rows": ann_vlm_pred,
                "gt_rows": gt_g_editor_rows,
                "gt_data": gt_g,
                "gt_present": gt_g_is_present,
                "subtype_options": GDT_FEATURE_OPTIONS,
                "instances_n": len(gt_g_editor_rows),
                "pred_hint": "推理侧=检测类（YOLO）标注+VLM；真值评估范围=标注目标检测(GT-B)实例，条数可不一致",
            },
            audit_view,
        ]

        pipeline_tree = []
        first_error = None
        for node in PIPELINE_NODES:
            view = next((v for v in stage_views if v["id"] == node["id"]), {})
            has_pred = bool(view.get("pred_rows")) or bool(view.get("pred"))
            if view.get("pred_rows") == [] and view.get("panel") != "audit":
                has_pred = False
            if node["id"] == "audit":
                has_pred = bool(results)
            gt_present = bool(view.get("gt_present"))
            status = "ok" if has_pred else "empty"
            if entry.get("status") == "FAILED" and not first_error:
                first_error = node["id"]
                status = "error"
            pipeline_tree.append({**node, "has_pred": has_pred, "gt_present": gt_present, "status": status})

        completeness = None
        align_path = root / "drawings" / drawing_id / "gt_align.json"
        if align_path.is_file():
            try:
                completeness = json.loads(align_path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                completeness = None

        # 文本规则溯源：挂到审核行，供「审核结果 / 未送审核」展开
        tac = (completeness or {}).get("text_audit_completeness") if isinstance(completeness, dict) else None
        if isinstance(tac, dict):
            by_rid = {
                str(x.get("rule_id")): x
                for x in (tac.get("per_rule") or [])
                if isinstance(x, dict) and x.get("rule_id")
            }
            for row in audit_view.get("pred_rows") or []:
                if not isinstance(row, dict):
                    continue
                tip = by_rid.get(str(row.get("rule_id") or ""))
                if tip:
                    row["text_trace"] = tip

        return {
            "run_id": run_id,
            "drawing_id": drawing_id,
            "entry": entry,
            "stages": stages,
            "stage_views": stage_views,
            "pipeline_tree": pipeline_tree,
            "first_error_node": first_error,
            "pred_report": pred,
            "pred_text_fields": pred_fields,
            "pred_symbols": unified,
            "gt_c": gt_map,
            "gt_e": gt_e,
            "gt_g": gt_g,
            "gt_a": gt_a,
            "gt_b": gt_b,
            "completeness": completeness,
            "image_asset": image_asset,
            "rule_ids": man.get("rule_ids") or [],
            "dataset_id": ds_id,
            "audit_source": str(man.get("audit_source") or "pred"),
            "failure_class_hint": entry.get("failure_class") or "",
        }

    @staticmethod
    def _load_layout_dets(stage_dir: Path) -> Optional[Dict[str, Any]]:
        """版面 YOLO 检测结果：stages/layout → meta 快照路径 → text_coord stage1。"""
        layout_dir = stage_dir / "layout"
        for name in ("layout_dets.json", "detections.json"):
            local = layout_dir / name
            if local.is_file():
                try:
                    return json.loads(local.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    pass

        meta_dir = stage_dir / "meta"
        if meta_dir.is_dir():
            for snap in sorted(meta_dir.glob("*_status.json"), reverse=True):
                try:
                    arts = json.loads(snap.read_text(encoding="utf-8")).get("parse_artifacts") or {}
                except (OSError, json.JSONDecodeError):
                    continue
                for key in ("layout_detections_json", "detections_json"):
                    p = arts.get(key)
                    if p and Path(str(p)).is_file():
                        try:
                            return json.loads(Path(str(p)).read_text(encoding="utf-8"))
                        except (OSError, json.JSONDecodeError):
                            continue
                tc = arts.get("text_coord_dir")
                if tc:
                    det = Path(str(tc)) / "stage1_layout" / "detections.json"
                    if det.is_file():
                        try:
                            return json.loads(det.read_text(encoding="utf-8"))
                        except (OSError, json.JSONDecodeError):
                            pass
        return None

    @staticmethod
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

    @staticmethod
    def _summarize_text_ocr(coord_meta: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        lines: List[Dict[str, Any]] = []
        for cid, block in ((coord_meta or {}).get("ocr_data") or {}).items():
            for line in block.get("lines") or []:
                lines.append(
                    {
                        "crop_id": cid,
                        "text": line.get("text"),
                        "score": line.get("score"),
                        "box_page": line.get("box_page"),
                    }
                )
        return {"line_count": len(lines), "lines": lines[:200]}

    @staticmethod
    def _summarize_ann_ocr(annotations: Optional[List[Any]]) -> Dict[str, Any]:
        rows = []
        for ann in annotations or []:
            if not isinstance(ann, dict):
                continue
            rows.append(
                {
                    "annotation_id": ann.get("annotation_id"),
                    "class_name": ann.get("class_name"),
                    "content": ann.get("content"),
                }
            )
        return {"count": len(rows), "items": rows[:200]}

    @staticmethod
    def _summarize_ann_vlm(annotations: Optional[List[Any]]) -> Dict[str, Any]:
        rows = []
        for ann in annotations or []:
            if not isinstance(ann, dict):
                continue
            rows.append(
                {
                    "annotation_id": ann.get("annotation_id"),
                    "class_name": ann.get("class_name"),
                    "vlm_json": ann.get("vlm_json"),
                    "vlm_summary": ann.get("vlm_summary"),
                }
            )
        return {"count": len(rows), "items": rows[:120]}

    def accept_gt_c(
        self,
        run_id: str,
        drawing_id: str,
        *,
        rule_id: str,
        expected_status: Optional[str] = None,
        notes: str = "",
        reviewer: str = "eval-expert",
        use_pred: bool = True,
        instances: Optional[List[Dict[str, Any]]] = None,
        pending_review: bool = False,
    ) -> Dict[str, Any]:
        """锁定 GT-C。

        - 标注类：优先按实例列表写入 per_annotation（bbox + expected），跨 run 用 IoU/id 对齐
        - 文本类或未给 instances：仍写规则级 expected_status；use_pred 时可从 item_details 自动生成实例
        - pending_review=True：标为「待定」供专家核验，不计入正确率分母
        """
        trace = self.drawing_trace(run_id, drawing_id)
        pred = trace.get("pred_report") or {}
        results = pred.get("results") or []
        hit = next((r for r in results if str(r.get("rule_id")) == rule_id), None)
        if not hit and use_pred and not instances:
            raise ValueError(f"pred 中无规则 {rule_id}")

        # 从 audit stage_view 取已对齐 bbox 的明细
        audit_view = next(
            (v for v in (trace.get("stage_views") or []) if v.get("id") == "audit"),
            {},
        )
        view_row = next(
            (r for r in (audit_view.get("pred_rows") or []) if str(r.get("rule_id")) == rule_id),
            None,
        )
        detail_src = list((view_row or {}).get("details") or [])

        per_annotation: List[Dict[str, Any]] = []
        supports_inst = bool((view_row or {}).get("supports_instance_gt"))
        if instances is not None:
            for i, inst in enumerate(instances):
                if not isinstance(inst, dict):
                    continue
                exp_i = str(inst.get("expected") or "").upper()
                if exp_i not in GT_C_STATUSES:
                    continue
                bbox = inst.get("bbox")
                if isinstance(bbox, list) and len(bbox) >= 4:
                    bbox = [float(x) for x in bbox[:4]]
                else:
                    bbox = None
                per_annotation.append(
                    {
                        "gt_id": str(inst.get("gt_id") or f"gt_{rule_id}_{i}"),
                        "annotation_id": str(inst.get("annotation_id") or ""),
                        "bbox": bbox,
                        "class_name": str(inst.get("class_name") or ""),
                        "content": str(inst.get("content") or ""),
                        "expected": exp_i,
                        "reason": str(inst.get("reason") or ""),
                        # 只信实例自身标记；勿 or 请求体 pending_review，否则「确认一条」会把兄弟待定又写回本条
                        "pending_review": bool(inst.get("pending_review")),
                    }
                )
            # 标注实例规则提交了空列表：用明细 + 规则级期望兜底，避免落成「文本区」真值
            if supports_inst and not per_annotation and detail_src:
                fallback_exp = str(expected_status or "").upper()
                if fallback_exp not in GT_C_STATUSES:
                    fallback_exp = "SKIP" if str((hit or {}).get("audit_status") or "").upper() == "SKIP" else "PASS"
                for i, d in enumerate(detail_src):
                    if not isinstance(d, dict):
                        continue
                    if not (d.get("annotation_id") or d.get("bbox")):
                        continue
                    bbox = d.get("bbox")
                    if isinstance(bbox, list) and len(bbox) >= 4:
                        bbox = [float(x) for x in bbox[:4]]
                    else:
                        bbox = None
                    per_annotation.append(
                        {
                            "gt_id": str(d.get("gt_id") or f"gt_{rule_id}_{i}"),
                            "annotation_id": str(d.get("annotation_id") or ""),
                            "bbox": bbox,
                            "class_name": str(d.get("class_name") or ""),
                            "content": str(d.get("content") or ""),
                            "expected": fallback_exp,
                            "reason": str(d.get("reason") or ""),
                            "pending_review": bool(pending_review),
                        }
                    )
        elif use_pred and detail_src and supports_inst:
            # 一键接纳：以当前 pred 各实例状态为真值
            for i, d in enumerate(detail_src):
                if not isinstance(d, dict):
                    continue
                if not (d.get("annotation_id") or d.get("bbox")):
                    continue
                exp_i = str(d.get("item_status") or "").upper()
                if exp_i not in GT_C_STATUSES:
                    continue
                bbox = d.get("bbox")
                if isinstance(bbox, list) and len(bbox) >= 4:
                    bbox = [float(x) for x in bbox[:4]]
                else:
                    bbox = None
                per_annotation.append(
                    {
                        "gt_id": str(d.get("gt_id") or f"gt_{rule_id}_{i}"),
                        "annotation_id": str(d.get("annotation_id") or ""),
                        "bbox": bbox,
                        "class_name": str(d.get("class_name") or ""),
                        "content": str(d.get("content") or ""),
                        "expected": exp_i,
                        "reason": str(d.get("reason") or ""),
                        "pending_review": bool(pending_review),
                    }
                )

        if per_annotation:
            exps = {x["expected"] for x in per_annotation}
            if "FAIL" in exps:
                status = "FAIL"
            elif "PASS" in exps:
                status = "PASS"
            elif "SKIP" in exps:
                status = "SKIP"
            else:
                status = "PASS"
            if expected_status and str(expected_status).upper() in GT_C_STATUSES:
                # 允许人工覆盖规则级汇总，但默认由实例推导
                status = str(expected_status).upper()
        else:
            status = (expected_status or (hit or {}).get("audit_status") or "").upper()
            if status not in GT_C_STATUSES:
                raise ValueError("expected_status 须为 PASS / FAIL / SKIP")

        issues = []
        if hit:
            for it in hit.get("issue_list") or []:
                issues.append(
                    {
                        "reason": it.get("reason") or "",
                        "field_name": it.get("field_name"),
                        "annotation_id": it.get("annotation_id"),
                    }
                )
        rule_pending = bool(pending_review)
        if per_annotation:
            # 规则级 pending = 是否仍有实例待定（确认一条时其它待定实例可保留）
            rule_pending = any(bool(x.get("pending_review")) for x in per_annotation)
        payload = {
            "drawing_id": drawing_id,
            "page": 1,
            "rule_id": rule_id,
            "expected_status": status,
            "expected_issues": issues if status == "FAIL" else [],
            "per_annotation": per_annotation,
            "reviewer": reviewer,
            "reviewed_at": _utc_now(),
            "notes": notes,
            "source_run_id": run_id,
            "pred_audit_status": (hit or {}).get("audit_status"),
            "gt_granularity": "instance" if per_annotation else "rule",
            "pending_review": rule_pending,
        }
        path = self.datasets.write_gt_c(str(trace["dataset_id"]), drawing_id, payload)
        return {"path": str(path), "gt": payload}

    def accept_gt_structured(
        self,
        run_id: str,
        drawing_id: str,
        *,
        kind: str,
        reviewer: str = "eval-expert",
        notes: str = "",
        payload: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        kind = kind.upper()
        trace = self.drawing_trace(run_id, drawing_id)
        ds_id = str(trace["dataset_id"])
        view = next((v for v in trace.get("stage_views") or [] if v.get("gt") == kind), None)
        filename = _GT_FILENAME.get(kind)
        if not filename or filename == "_audit":
            raise ValueError("kind 须为 A/B/D/E/F/G；GT-C 请用 gt-c 接口")

        if payload is not None:
            data = payload
        elif kind == "E":
            raw = trace.get("pred_text_fields")
            # pred merged 可能是 {text_areas: ...} 或直接四块
            if isinstance(raw, dict) and "text_areas" not in raw and any(
                k in raw for k in ("title_block", "bom", "revisions", "technical_requirements", "additional_block")
            ):
                data = raw
            elif isinstance(raw, dict):
                data = raw
            else:
                data = None
            if data is not None:
                from eval_console_service.gt_text import normalize_gt_e_payload

                data = normalize_gt_e_payload(data, drawing_id=drawing_id)
        elif kind == "G":
            data = (trace.get("pred_symbols") or {}).get("annotations") if isinstance(trace.get("pred_symbols"), dict) else trace.get("pred_symbols")
        elif kind == "A":
            data = (view or {}).get("pred")
        elif kind == "B":
            unified = trace.get("pred_symbols")
            data = {"annotations": (unified or {}).get("annotations") or []} if isinstance(unified, dict) else unified
        elif kind == "D":
            data = (view or {}).get("pred")
        elif kind == "F":
            data = (view or {}).get("pred")
        else:
            data = None
        if data is None:
            raise ValueError(f"无可用 pred 可接纳为 GT-{kind}")
        if isinstance(data, dict):
            data = dict(data)
            data["_meta"] = {
                "source_run_id": run_id,
                "reviewer": reviewer,
                "reviewed_at": _utc_now(),
                "notes": notes,
                "accepted_from_pred": payload is None,
            }
        path = self.datasets.write_gt_json(ds_id, drawing_id, filename=filename, payload=data)
        return {"path": str(path), "gt": kind, "filename": filename}

    def save_gt_g_subtypes(
        self,
        run_id: str,
        drawing_id: str,
        items: List[Dict[str, Any]],
        *,
        reviewer: str = "eval-expert",
        notes: str = "",
        recompute_align: bool = True,
    ) -> Dict[str, Any]:
        """溯源页保存 GT-G 细类；可选重算完整性 ExpectedAudited。"""
        root = self._root(run_id)
        man = self._read_manifest(root) or {}
        ds_id = str(man.get("dataset_id") or "")
        if not ds_id:
            raise ValueError("Run 缺少 dataset_id")
        out = self.datasets.save_gt_g_subtypes(
            ds_id,
            drawing_id,
            items,
            reviewer=reviewer,
            notes=notes,
            source_run_id=run_id,
        )
        if recompute_align:
            try:
                align = self.gt_completeness(run_id, drawing_id, recompute=True)
                out["gt_align"] = align
            except Exception:  # noqa: BLE001
                out["gt_align"] = None
        return out

    def build_report_md(self, run_id: str) -> str:
        from eval_console_service.report import render_gt_c_report

        man = self.get_run(run_id)
        return render_gt_c_report(self, man)

    def export_text_bundle_zip(self, run_id: str) -> Tuple[bytes, str, Dict[str, Any]]:
        """整 Run 文本区推理导出：每图一子目录，含 text_parse.json + text_rules_gt.json。

        返回 (zip_bytes, download_filename, summary)。
        """
        from eval_console_service.export_bundle import (
            collect_text_rules_for_run,
            pack_text_export_zip,
        )

        root = self._root(run_id)
        man = self._read_manifest(root) or {}
        if not man:
            raise FileNotFoundError(run_id)
        dataset_id = str(man.get("dataset_id") or "")
        run_rule_ids = [str(x) for x in (man.get("rule_ids") or [])]
        try:
            all_rules = list(self.gateway.list_rules() or [])
        except Exception:  # noqa: BLE001
            all_rules = []
        # 扫一张图的 pred，补全规则列表（gateway 不可达时）
        sample_results: List[Dict[str, Any]] = []
        for entry in man.get("drawings") or []:
            did = str(entry.get("drawing_id") or "")
            pred_path = root / "drawings" / did / "pred_report.json"
            if pred_path.is_file():
                try:
                    pred = json.loads(pred_path.read_text(encoding="utf-8"))
                    sample_results = list(pred.get("results") or [])
                    break
                except Exception:  # noqa: BLE001
                    continue
        text_rules = collect_text_rules_for_run(
            run_rule_ids=run_rule_ids,
            all_rules=all_rules,
            pred_results=sample_results,
        )
        if not text_rules:
            # 仍允许导出纯解析；rules_gt 为空 items
            text_rules = []
        zip_bytes, summary = pack_text_export_zip(
            run_id=str(man.get("run_id") or run_id),
            dataset_id=dataset_id,
            drawings=list(man.get("drawings") or []),
            run_root=root,
            read_gt_c=self.datasets.read_gt_c,
            text_rules=text_rules,
        )
        fname = f"{run_id}_text_export.zip"
        return zip_bytes, fname, summary

    @staticmethod
    def _summarize_payload(payload: Any, *, max_chars: int = 2400) -> Any:
        """阶段产物摘要，供溯源页可视化（截断大 JSON）。"""
        if payload is None:
            return None
        try:
            text = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
        except TypeError:
            text = str(payload)
        if len(text) > max_chars:
            return {"_truncated": True, "_chars": len(text), "preview": text[:max_chars] + "\n…"}
        return payload

    @staticmethod
    def _load_json_from_stages(stage_dir: Path, dirs: List[str], *, prefer: tuple) -> Optional[Any]:
        if not stage_dir.is_dir():
            return None
        for dname in dirs:
            d = stage_dir / dname
            if not d.is_dir():
                continue
            for name in prefer:
                p = d / name
                if p.is_file():
                    try:
                        return json.loads(p.read_text(encoding="utf-8"))
                    except Exception:
                        continue
            for p in sorted(d.glob("*.json")):
                try:
                    return json.loads(p.read_text(encoding="utf-8"))
                except Exception:
                    continue
        return None

    def _execute(self, run_id: str) -> None:
        """批量入队 gateway（页×轨由 ARQ worker 并行），再并发等待各图完成。"""
        root = self._root(run_id)
        try:
            self._set_status(run_id, "RUNNING")
            # 执行起点（与 created_at 一起供总耗时；重跑后 created_at 已刷新）
            with self._lock:
                man0 = self._read_manifest(root) or {}
                if not man0.get("started_at"):
                    man0["started_at"] = _utc_now()
                    self._write_manifest(root, man0)
            man = self._read_manifest(root) or {}
            dataset_id = str(man.get("dataset_id"))
            rule_ids = list(man.get("rule_ids") or [])
            pages_override = man.get("pages_override")
            ds = self.datasets.get_dataset(dataset_id)
            ds_root = Path(ds["path"])
            drawings_meta = {str(d["drawing_id"]): d for d in ds.get("drawings") or []}
            entries = list(man.get("drawings") or [])
            total = len(entries)
            self._append_log(root, f"批量入队 {total} 张图纸 → gateway（worker 自行并行消费）")

            # —— 阶段 1：一次性全部入队（不等待完成）——
            queued: List[Dict[str, Any]] = []
            done = failed = skipped = 0
            reuse_parse = bool(man.get("reuse_parse"))
            audit_source = str(man.get("audit_source") or "pred").strip().lower()
            parse_cache = dict(man.get("parse_cache") or {})
            need_text, need_ann = self._rule_track_needs(rule_ids)
            if audit_source == "gt_e":
                self._append_log(root, "模式=真值送审（审核消费 GT-E，不跑推理解析）")
            elif audit_source == "gt_ann":
                self._append_log(root, "模式=标注真值送审（审核消费标注全量包，不跑推理解析）")
            for i, entry in enumerate(entries):
                did = str(entry.get("drawing_id"))
                try:
                    dmeta = drawings_meta[did]
                    src = self.datasets.resolve_source(ds_root, dmeta)
                    if not src:
                        raise FileNotFoundError(f"源文件不存在: {did}")
                    pages = pages_override or self._pages_spec(dmeta)
                    orig_name = str(dmeta.get("original_filename") or did)
                    task_label = f"eval:{run_id}:{did}"
                    used_reuse = False
                    create: Dict[str, Any]
                    if audit_source == "gt_e":
                        gt_e = self.datasets.read_gt_json(dataset_id, did, "text_fields.json")
                        if not isinstance(gt_e, dict):
                            skipped += 1
                            self._update_drawing(
                                run_id,
                                did,
                                status="SKIPPED",
                                error="无字段真值 GT-E，未送审",
                                failure_class="no_gt_e",
                                timing={"wall_sec": 0, "stages": {}},
                            )
                            self._append_log(root, f"[{i+1}/{total}] 跳过 {did}（无 GT-E）")
                            self._patch_progress(run_id, skipped=skipped, failed=failed, done=done)
                            continue
                        payload = normalize_gt_e_payload(gt_e, drawing_id=did)
                        text_areas = {k: list(payload.get(k) or []) for k in TEXT_AREA_KEYS}
                        create = self.gateway.create_job_from_text_areas(
                            src,
                            rule_ids,
                            text_areas,
                            pages=pages,
                            source_filename=orig_name,
                            task_name=task_label,
                            origin="eval",
                        )
                    elif audit_source == "gt_ann":
                        gt_dir = ds_root / "drawings" / did / "gt"
                        anns = annotations_for_oracle_audit(gt_dir)
                        if not anns:
                            skipped += 1
                            self._update_drawing(
                                run_id,
                                did,
                                status="SKIPPED",
                                error="无标注解析全量包，未送审",
                                failure_class="no_gt_ann",
                                timing={"wall_sec": 0, "stages": {}},
                            )
                            self._append_log(root, f"[{i+1}/{total}] 跳过 {did}（无标注全量包）")
                            self._patch_progress(run_id, skipped=skipped, failed=failed, done=done)
                            continue
                        create = self.gateway.create_job_from_annotations(
                            src,
                            rule_ids,
                            anns,
                            pages=pages,
                            source_filename=orig_name,
                            task_name=task_label,
                            origin="eval",
                        )
                    elif reuse_parse:
                        cache_ent = parse_cache.get(did) or {}
                        src_ids = [str(x) for x in (cache_ent.get("gateway_job_ids") or []) if x]
                        can_reuse = bool(src_ids) and (not need_text or cache_ent.get("text_ok")) and (
                            not need_ann or cache_ent.get("ann_ok")
                        )
                        if can_reuse:
                            try:
                                jobs_payload: List[Dict[str, Any]] = []
                                for sid in src_ids:
                                    cloned = self.gateway.clone_audit(sid, rule_ids)
                                    jobs_payload.extend(cloned.get("jobs") or [])
                                    if cloned.get("job_id") and not (cloned.get("jobs") or []):
                                        jobs_payload.append(cloned)
                                create = {"jobs": jobs_payload}
                                used_reuse = True
                            except Exception as clone_exc:  # noqa: BLE001
                                self._append_log(
                                    root,
                                    f"  复用解析失败，回退全量 {did}: {clone_exc}",
                                )
                                create = self.gateway.create_job_from_path(
                                    src,
                                    rule_ids,
                                    pages=pages,
                                    parse_tracks=_normalize_parse_tracks(man.get("parse_tracks")),
                                    source_filename=orig_name,
                                    task_name=task_label,
                                    origin="eval",
                                )
                        else:
                            create = self.gateway.create_job_from_path(
                                src,
                                rule_ids,
                                pages=pages,
                                parse_tracks=_normalize_parse_tracks(man.get("parse_tracks")),
                                source_filename=orig_name,
                                task_name=task_label,
                                origin="eval",
                            )
                    else:
                        create = self.gateway.create_job_from_path(
                            src,
                            rule_ids,
                            pages=pages,
                            parse_tracks=_normalize_parse_tracks(man.get("parse_tracks")),
                            source_filename=orig_name,
                            task_name=task_label,
                            origin="eval",
                        )
                    job_ids = self._collect_job_ids(create)
                    if not job_ids:
                        raise RuntimeError(f"未返回 job_id: {create}")
                    self._update_drawing(
                        run_id,
                        did,
                        status="RUNNING",
                        gateway_job_ids=job_ids,
                        failure_class="",
                        reuse_parse=used_reuse,
                    )
                    queued.append(
                        {
                            "drawing_id": did,
                            "job_ids": job_ids,
                            "index": i,
                            "t0": time.time(),
                            "reuse_parse": used_reuse,
                        }
                    )
                    mode = (
                        "文本真值送审"
                        if audit_source == "gt_e"
                        else (
                            "标注真值送审"
                            if audit_source == "gt_ann"
                            else ("复用解析+审核" if used_reuse else "全量解析+审核")
                        )
                    )
                    self._append_log(root, f"[{i+1}/{total}] 已入队 {did} ({mode}) jobs={job_ids}")
                except Exception as exc:
                    failed += 1
                    fc = classify_failure(exc)
                    self._update_drawing(
                        run_id,
                        did,
                        status="FAILED",
                        error=str(exc),
                        failure_class=fc,
                        timing={"wall_sec": 0, "stages": {}},
                    )
                    self._append_log(root, f"入队失败 {did} class={fc}: {exc}")
            self._patch_progress(run_id, current="", done=done, failed=failed, skipped=skipped)

            # —— 阶段 2：并发等待（与入队图数对齐，避免「等槽位期间解析已完成」导致分轨计时缺失）——
            # wait_job 仅为 HTTP 轮询，开销远小于漏采 parse_*_sec；上限防止极端大批次压垮本机。
            max_waiters = max(1, min(len(queued), 32))

            def _wait_one(item: Dict[str, Any]) -> Dict[str, Any]:
                did = str(item["drawing_id"])
                job_ids = list(item["job_ids"])
                t_enqueue = float(item["t0"])
                i = int(item["index"])
                t_wait_start = time.time()
                queue_wait = round(max(0.0, t_wait_start - t_enqueue), 3)
                jobs_final = []
                # 分轨计时：running→done；skipped / 漏采 running 不计时（避免各轨同显示端到端大数）
                stage_start: Dict[str, float] = {}
                stage_done: Dict[str, float] = {}
                stage_skip: set = set()

                def _observe_tracks(ps: Dict[str, Any], aus: Dict[str, Any], now: float) -> None:
                    mapping = {
                        "parse_text": str((ps or {}).get("text") or "").lower(),
                        "parse_ann": str((ps or {}).get("annotations") or "").lower(),
                        "audit_text": str((aus or {}).get("text") or "").lower(),
                        "audit_ann": str((aus or {}).get("annotations") or "").lower(),
                    }
                    for key, st in mapping.items():
                        if key in stage_done or key in stage_skip:
                            continue
                        if st == "skipped":
                            stage_skip.add(key)
                            continue
                        if st == "running" and key not in stage_start:
                            stage_start[key] = now
                        if st in ("done", "failed"):
                            if key in stage_start:
                                stage_done[key] = now
                            else:
                                # 从未采到 running（复用 / 漏采）：不计时，避免把「入队→结束」整段误记成各轨同一大数
                                stage_skip.add(key)

                def _partial_stages() -> Dict[str, Any]:
                    out: Dict[str, Any] = {}
                    for key, end in stage_done.items():
                        start = stage_start.get(key)
                        if start is None:
                            continue
                        out[f"{key}_sec"] = round(end - start, 3)
                    parse_vals = [out[k] for k in ("parse_text_sec", "parse_ann_sec") if k in out]
                    audit_vals = [out[k] for k in ("audit_text_sec", "audit_ann_sec") if k in out]
                    if parse_vals:
                        out["parse_sec"] = round(sum(parse_vals), 3)
                    if audit_vals:
                        out["audit_sec"] = round(sum(audit_vals), 3)
                    return out

                def _flush_partial_timing() -> None:
                    """轨一结束就写入 manifest，前端不必等整张图 wait 完才显示秒数。"""
                    partial = _partial_stages()
                    if not partial:
                        return
                    with self._lock:
                        man_p = self._read_manifest(root) or {}
                        for d in man_p.get("drawings") or []:
                            if str(d.get("drawing_id")) != did:
                                continue
                            old = dict(d.get("timing") or {})
                            stages_old = dict(old.get("stages") or {})
                            stages_old.update(partial)
                            d["timing"] = {**old, "stages": stages_old}
                            break
                        self._write_manifest(root, man_p)

                for jid in job_ids:
                    last_tick_key = {"k": ""}

                    def _tick(job: Dict[str, Any], _jid: str = jid) -> None:
                        st = str(job.get("status") or "")
                        ps = job.get("parse_status") or {}
                        aus = job.get("audit_status") or {}
                        before = set(stage_done.keys())
                        _observe_tracks(ps, aus, time.time())
                        if set(stage_done.keys()) != before:
                            _flush_partial_timing()
                        key = f"{st}|{ps.get('text')}|{ps.get('annotations')}|{aus.get('text')}|{aus.get('annotations')}"
                        if key == last_tick_key["k"]:
                            return
                        last_tick_key["k"] = key
                        te = ps.get("text_error") or aus.get("text_error") or ""
                        ae = ps.get("annotations_error") or aus.get("annotations_error") or ""
                        extra = f" | 轨错误 text={te or '-'} ann={ae or '-'}" if (te or ae) else ""
                        self._append_log(
                            root,
                            f"  进度 {_jid}: {st} | 解析 text={ps.get('text')} ann={ps.get('annotations')} | "
                            f"审核 text={aus.get('text')} ann={aus.get('annotations')}{extra}",
                        )

                    self._append_log(root, f"[{i+1}/{total}] 等待 gateway job={jid} ({did})")
                    final = self.gateway.wait_job(jid, on_tick=_tick)
                    _observe_tracks(final.get("parse_status") or {}, final.get("audit_status") or {}, time.time())
                    jobs_final.append(final)
                    if str(final.get("status") or "").upper() == "FAILED":
                        raise RuntimeError(final.get("error_message") or f"job {jid} FAILED")
                self._materialize_stages(root, did, jobs_final)
                pred = self._merge_reports(jobs_final)
                pred_path = root / "drawings" / did / "pred_report.json"
                pred_path.parent.mkdir(parents=True, exist_ok=True)
                pred_path.write_text(json.dumps(pred, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                try:
                    self._compute_and_write_gt_align(run_id, did, pred)
                except Exception as align_exc:  # noqa: BLE001
                    self._append_log(root, f"[{did}] GT 完整性对齐跳过: {align_exc}")
                overall = str(pred.get("overall_status") or "")
                t_end = time.time()
                elapsed_with_queue = round(t_end - t_enqueue, 3)
                wait_active = round(t_end - t_wait_start, 3)
                # 本地 waiter 槽位有限：入队后 gateway 可能已跑完，wait 几乎瞬时返回，
                # 若仍把「等槽位」算成排队、有效≈0，会严重低估。此时端到端计入有效，排队清零。
                if wait_active < 0.5 and elapsed_with_queue > wait_active + 0.5:
                    active = elapsed_with_queue
                    queue_wait = 0.0
                else:
                    active = wait_active
                stages: Dict[str, Any] = {
                    "queue_wait_sec": queue_wait,
                    "active_sec": active,
                    "total_sec": active,
                    "elapsed_with_queue_sec": elapsed_with_queue,
                }
                for key, end in stage_done.items():
                    start = stage_start.get(key)
                    if start is None:
                        continue
                    stages[f"{key}_sec"] = round(end - start, 3)
                parse_vals = [stages[k] for k in ("parse_text_sec", "parse_ann_sec") if k in stages]
                audit_vals = [stages[k] for k in ("audit_text_sec", "audit_ann_sec") if k in stages]
                if parse_vals:
                    stages["parse_sec"] = round(sum(parse_vals), 3)
                if audit_vals:
                    stages["audit_sec"] = round(sum(audit_vals), 3)
                self._update_drawing(
                    run_id,
                    did,
                    status="DONE",
                    gateway_job_ids=job_ids,
                    error="",
                    failure_class="audit_content" if overall == "FAIL" else "",
                    # wall_sec = 有效处理；failure_class 仅入库供过滤，UI 不再展示
                    timing={"wall_sec": active, "stages": stages},
                    audit_overall=overall,
                )
                self._append_log(
                    root,
                    f"完成 {did} jobs={job_ids} 有效={active}s 排队={queue_wait}s "
                    f"解析 text={stages.get('parse_text_sec', '—')}s ann={stages.get('parse_ann_sec', '—')}s "
                    f"审核 text={stages.get('audit_text_sec', '—')}s ann={stages.get('audit_ann_sec', '—')}s "
                    f"审核结果={overall or 'N/A'}",
                )
                return {"drawing_id": did, "ok": True}

            if queued:
                with ThreadPoolExecutor(max_workers=max_waiters) as pool:
                    futs = {pool.submit(_wait_one, item): item for item in queued}
                    for fut in as_completed(futs):
                        item = futs[fut]
                        did = str(item["drawing_id"])
                        try:
                            fut.result()
                            done += 1
                        except Exception as exc:
                            failed += 1
                            fc = classify_failure(exc)
                            wall = round(time.time() - float(item["t0"]), 3)
                            self._update_drawing(
                                run_id,
                                did,
                                status="FAILED",
                                error=str(exc),
                                failure_class=fc,
                                timing={"wall_sec": wall, "stages": {}},
                            )
                            self._append_log(root, f"失败 {did} class={fc}: {exc}")
                        self._patch_progress(run_id, current=did, done=done, failed=failed, skipped=skipped)

            final_status = "DONE" if failed == 0 else ("PARTIAL" if done or skipped else "FAILED")
            self._set_status(run_id, final_status)
            man_end = self._read_manifest(root) or {}
            run_total = latency_from_manifest(man_end).get("run_total_sec")
            total_msg = f" 总耗时={run_total}s" if run_total is not None else ""
            self._append_log(
                root,
                f"Run 结束 status={final_status} done={done} skipped={skipped} failed={failed}{total_msg}",
            )
            try:
                md = self.build_report_md(run_id)
                (root / "report.md").write_text(md, encoding="utf-8")
            except Exception as exc:  # noqa: BLE001
                self._append_log(root, f"报告生成跳过: {exc}")
        except Exception as exc:
            self._set_status(run_id, "FAILED", error_message=str(exc))
            self._append_log(root, f"Run 异常: {exc}")
        finally:
            with self._lock:
                self._threads.pop(run_id, None)

    def _load_pred_annotations_for_align(self, root: Path, drawing_id: str) -> List[Dict[str, Any]]:
        stage_dir = root / "drawings" / drawing_id / "stages"
        unified = self._load_json_from_stages(
            stage_dir, ["unified"], prefer=("unified_drawing.json",)
        )
        anns = (unified or {}).get("annotations") if isinstance(unified, dict) else None
        if not isinstance(anns, list):
            return []
        # 优先 YOLO 检测框；无 source 时全收
        out: List[Dict[str, Any]] = []
        for a in anns:
            if not isinstance(a, dict):
                continue
            src = str(a.get("source") or "YOLO").upper()
            if src and src not in {"YOLO", "DET", "DETECTION", ""}:
                # OCR-only 行不参与检测对齐
                if src == "OCR":
                    continue
            out.append(a)
        return out

    def _rules_for_expected_plan(self, man: Dict[str, Any], pred: Dict[str, Any]) -> List[Dict[str, Any]]:
        """拼装规则摘要：优先 gateway list_rules，缺省用 pred.results 字段。"""
        want = {str(x) for x in (man.get("rule_ids") or []) if x}
        by_id: Dict[str, Dict[str, Any]] = {}
        try:
            for rule in self.gateway.list_rules() or []:
                rid = str(rule.get("rule_id") or "")
                if rid and (not want or rid in want):
                    by_id[rid] = rule
        except Exception:  # noqa: BLE001
            pass
        for r in pred.get("results") or []:
            if not isinstance(r, dict):
                continue
            rid = str(r.get("rule_id") or "")
            if not rid or (want and rid not in want):
                continue
            if rid not in by_id:
                by_id[rid] = {
                    "rule_id": rid,
                    "name": r.get("rule_name") or rid,
                    "rule_type": r.get("rule_type") or "",
                    "target_area_or_class": r.get("target") or "",
                    "annotation_type": r.get("annotation_type"),
                }
            else:
                # 补 target
                if not by_id[rid].get("target_area_or_class") and r.get("target"):
                    by_id[rid]["target_area_or_class"] = r.get("target")
        if want:
            return [by_id[r] for r in want if r in by_id] or list(by_id.values())
        return list(by_id.values())

    def _compute_and_write_gt_align(
        self,
        run_id: str,
        drawing_id: str,
        pred: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        """写 gt_align.json：标注检测对齐 + 标注/文本应审计划（有对应 GT 时）。"""
        root = self._root(run_id)
        man = self._read_manifest(root) or {}
        ds_id = str(man.get("dataset_id") or "")
        if not ds_id:
            return None
        rules = self._rules_for_expected_plan(man, pred if isinstance(pred, dict) else {})
        out_dir = root / "drawings" / drawing_id
        out_dir.mkdir(parents=True, exist_ok=True)

        instances = self.datasets.read_gt_json(ds_id, drawing_id, "instances.json")
        if not isinstance(instances, dict):
            gt_b = self.datasets.read_gt_json(ds_id, drawing_id, "annotations.json")
            if isinstance(gt_b, dict):
                instances = self.datasets.refresh_instances_json(ds_id, drawing_id)

        align = None
        expected = None
        report = None
        if isinstance(instances, dict) and (instances.get("annotations") or []):
            pred_anns = self._load_pred_annotations_for_align(root, drawing_id)
            align = match_gt_pred_annotations(instances, pred_anns)
            expected = build_expected_audit_plan(instances, rules)
            report = build_completeness_report(
                instances_doc=instances,
                expected_plan=expected,
                align_doc=align,
                pred_results=(pred or {}).get("results") or [],
            )

        gt_table_tags = self.datasets.read_gt_json(ds_id, drawing_id, "table_tags.json")
        gt_e = self.datasets.read_gt_json(ds_id, drawing_id, "text_fields.json")
        expected_text = build_expected_text_audit_plan(
            rules=rules,
            table_tags_doc=gt_table_tags if isinstance(gt_table_tags, dict) else None,
            gt_e=gt_e,
            drawing_id=drawing_id,
        )
        pred_text_areas = None
        if isinstance(pred, dict):
            raw_ta = pred.get("text_areas")
            if isinstance(raw_ta, dict):
                pred_text_areas = raw_ta
            else:
                # pred_report 可能包一层 merged / unified
                for key in ("merged", "unified", "text_fields", "prediction"):
                    blob = pred.get(key)
                    if isinstance(blob, dict) and isinstance(blob.get("text_areas"), dict):
                        pred_text_areas = blob["text_areas"]
                        break
                    if isinstance(blob, dict) and any(
                        k in blob for k in ("title_block", "bom", "revisions", "technical_requirements", "additional_block")
                    ):
                        pred_text_areas = blob
                        break
                if pred_text_areas is None and any(
                    k in pred for k in ("title_block", "bom", "revisions", "technical_requirements", "additional_block")
                ):
                    pred_text_areas = pred
        # 与 drawing_trace 一致：优先 stage 里的 merged，再回退 unified
        if pred_text_areas is None:
            stage_dir = root / "drawings" / drawing_id / "stages"
            stage_fields = self._load_json_from_stages(
                stage_dir, ["text_fields", "unified"], prefer=("merged.json", "unified_drawing.json")
            )
            stage_unified = self._load_json_from_stages(
                stage_dir, ["unified"], prefer=("unified_drawing.json",)
            )
            pred_text_areas = _resolve_pred_text_areas(
                stage_unified if isinstance(stage_unified, dict) else None,
                stage_fields if isinstance(stage_fields, dict) else None,
            )
        text_area_align = build_text_area_presence_align(
            table_tags_doc=gt_table_tags if isinstance(gt_table_tags, dict) else None,
            gt_e=gt_e,
            pred_text_areas=pred_text_areas,
        )

        gt_c_by_rule: Dict[str, Any] = {}
        for pr in expected_text.get("per_rule") or []:
            rid = str((pr or {}).get("rule_id") or "")
            if not rid:
                continue
            doc = self.datasets.read_gt_c(ds_id, drawing_id, rid)
            if isinstance(doc, dict):
                gt_c_by_rule[rid] = doc
        text_audit_completeness = build_text_audit_completeness(
            expected_text=expected_text,
            pred_results=(pred or {}).get("results") or [],
            text_area_align=text_area_align,
            gt_e=gt_e,
            pred_text_areas=pred_text_areas,
            gt_c_by_rule=gt_c_by_rule,
        )

        if align is None and not (expected_text.get("rules_n") or 0) and not (
            text_area_align.get("gt_areas") or text_area_align.get("pred_areas")
        ):
            return None

        payload = {
            "run_id": run_id,
            "dataset_id": ds_id,
            "drawing_id": drawing_id,
            "align": align,
            "expected": expected,
            "completeness": report,
            "expected_text": expected_text,
            "text_area_align": text_area_align,
            "text_audit_completeness": text_audit_completeness,
        }
        (out_dir / "gt_align.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return payload

    def save_table_tags(
        self,
        run_id: str,
        drawing_id: str,
        items: List[Dict[str, Any]],
        *,
        reviewer: str = "eval-expert",
        notes: str = "",
        recompute_align: bool = True,
    ) -> Dict[str, Any]:
        root = self._root(run_id)
        man = self._read_manifest(root) or {}
        ds_id = str(man.get("dataset_id") or "")
        if not ds_id:
            raise ValueError("Run 缺少 dataset_id")
        out = self.datasets.save_table_tags(
            ds_id,
            drawing_id,
            items,
            reviewer=reviewer,
            notes=notes,
            source_run_id=run_id,
        )
        if recompute_align:
            try:
                pred_path = root / "drawings" / drawing_id / "pred_report.json"
                pred = json.loads(pred_path.read_text(encoding="utf-8")) if pred_path.is_file() else {}
                out["gt_align"] = self._compute_and_write_gt_align(run_id, drawing_id, pred)
            except Exception:  # noqa: BLE001
                out["gt_align"] = None
        return out

    def save_gt_e(
        self,
        run_id: str,
        drawing_id: str,
        payload: Dict[str, Any],
        *,
        reviewer: str = "eval-expert",
        notes: str = "",
        recompute_align: bool = True,
    ) -> Dict[str, Any]:
        root = self._root(run_id)
        man = self._read_manifest(root) or {}
        ds_id = str(man.get("dataset_id") or "")
        if not ds_id:
            raise ValueError("Run 缺少 dataset_id")
        out = self.datasets.save_gt_e(
            ds_id,
            drawing_id,
            payload,
            reviewer=reviewer,
            notes=notes,
            source_run_id=run_id,
        )
        if recompute_align:
            try:
                pred_path = root / "drawings" / drawing_id / "pred_report.json"
                pred = json.loads(pred_path.read_text(encoding="utf-8")) if pred_path.is_file() else {}
                out["gt_align"] = self._compute_and_write_gt_align(run_id, drawing_id, pred)
            except Exception:  # noqa: BLE001
                out["gt_align"] = None
        return out

    def gt_completeness(self, run_id: str, drawing_id: str, *, recompute: bool = False) -> Dict[str, Any]:
        """读取或重算图纸完整性对齐报告。"""
        root = self._root(run_id)
        path = root / "drawings" / drawing_id / "gt_align.json"
        if path.is_file() and not recompute:
            return json.loads(path.read_text(encoding="utf-8"))
        pred_path = root / "drawings" / drawing_id / "pred_report.json"
        pred = json.loads(pred_path.read_text(encoding="utf-8")) if pred_path.is_file() else {}
        out = self._compute_and_write_gt_align(run_id, drawing_id, pred)
        if not out:
            return {
                "run_id": run_id,
                "drawing_id": drawing_id,
                "error": "无可用真值：请上传 GT-A（+打标/GT-E）或 GT-B/instances",
            }
        return out

    def _materialize_stages(self, root: Path, drawing_id: str, jobs: List[Dict[str, Any]]) -> None:
        base = root / "drawings" / drawing_id / "stages"
        for job in jobs:
            jid = str(job.get("job_id") or "")
            work = Path(str(job.get("work_dir") or ""))
            drawing = job.get("drawing") or {}
            artifacts = dict(drawing.get("parse_artifacts") or {})
            parse_dir = work / "parse" if work.is_dir() else None
            if parse_dir and parse_dir.is_dir():
                unified = parse_dir / "unified_drawing.json"
                if unified.is_file() and "unified_model" not in artifacts:
                    artifacts["unified_model"] = str(unified)
                for cand in parse_dir.rglob("merged.json"):
                    if "text_coord" in str(cand) and "text_merged_json" not in artifacts:
                        artifacts["text_merged_json"] = str(cand)
                ann = parse_dir / "annotations"
                if ann.is_dir() and "annotation_output_dir" not in artifacts:
                    artifacts["annotation_output_dir"] = str(ann)
                meta = parse_dir / "text_coord" / "coord_meta.json"
                if meta.is_file() and "text_coord_meta" not in artifacts:
                    artifacts["text_coord_meta"] = str(meta)
                # text-extract 版面全类 detections（含 drawing），供 GT-A 展示
                tc_root = parse_dir / "text_coord"
                if tc_root.is_dir() and "layout_detections_json" not in artifacts:
                    for det_cand in tc_root.rglob("detections.json"):
                        if "stage1_layout" in det_cand.parts:
                            artifacts["layout_detections_json"] = str(det_cand)
                            break
                tc_dir = artifacts.get("text_coord_dir")
                if tc_dir and "layout_detections_json" not in artifacts:
                    det = Path(str(tc_dir)) / "stage1_layout" / "detections.json"
                    if det.is_file():
                        artifacts["layout_detections_json"] = str(det)

            for key, dest_name in (
                ("text_coord_meta", "layout"),
                ("layout_detections_json", "layout"),
                ("text_merged_json", "text_fields"),
                ("unified_model", "unified"),
                ("image_path", "inputs"),
            ):
                src = artifacts.get(key) or (drawing.get("image_path") if key == "image_path" else None)
                if not src:
                    continue
                sp = Path(str(src))
                if not sp.is_file():
                    continue
                dest_dir = base / dest_name
                dest_dir.mkdir(parents=True, exist_ok=True)
                dest_name_file = sp.name
                if key == "layout_detections_json":
                    dest_name_file = "layout_dets.json"
                shutil.copy2(sp, dest_dir / dest_name_file)

            ann_dir = artifacts.get("annotation_output_dir")
            if ann_dir and Path(str(ann_dir)).is_dir():
                dest = base / "symbols"
                dest.mkdir(parents=True, exist_ok=True)
                ann_path = Path(str(ann_dir))
                for name in (
                    "merged.json",
                    "export.csv",
                    "annotations.json",
                    "result.json",
                    "page_001of001_merged.json",
                    "page_001of001_yolo_dets.json",
                    "page_001of001_yolo_symbols.png",
                    "page_001of001_viz.png",
                ):
                    p = ann_path / name
                    if p.is_file():
                        dest_name = name
                        if name.startswith("page_") and "yolo_dets" in name:
                            dest_name = "yolo_dets.json"
                        shutil.copy2(p, dest / dest_name)
                for layout_det in sorted(ann_path.glob("*layout_dets.json")):
                    layout_dest = base / "layout"
                    layout_dest.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(layout_det, layout_dest / "layout_dets.json")
                    break
                crops = ann_path / "crops"
                if crops.is_dir():
                    n = sum(1 for _ in crops.glob("*.png"))
                    (dest / "_crops_count.txt").write_text(f"{n}\n", encoding="utf-8")

            if work.is_dir() and (work / "job.json").is_file():
                snap = base / "gateway_job" / jid
                snap.mkdir(parents=True, exist_ok=True)
                shutil.copy2(work / "job.json", snap / "job.json")

            parse_summary = {
                "job_id": jid,
                "parse_status": job.get("parse_status"),
                "audit_status": job.get("audit_status"),
                "parse_artifacts": artifacts,
            }
            (base / "meta").mkdir(parents=True, exist_ok=True)
            (base / "meta" / f"{jid}_status.json").write_text(
                json.dumps(parse_summary, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )

    @staticmethod
    def _merge_reports(jobs: List[Dict[str, Any]]) -> Dict[str, Any]:
        results = []
        overall = "PASS"
        for job in jobs:
            rep = job.get("report") or {}
            for r in rep.get("results") or []:
                results.append(r)
                if str(r.get("audit_status") or "").upper() == "FAIL":
                    overall = "FAIL"
            if str(rep.get("overall_status") or "").upper() == "FAIL":
                overall = "FAIL"
        return {
            "overall_status": overall,
            "job_ids": [j.get("job_id") for j in jobs],
            "results": results,
            "jobs_meta": [
                {
                    "job_id": j.get("job_id"),
                    "status": j.get("status"),
                    "page_1based": j.get("page_1based"),
                    "parse_status": j.get("parse_status"),
                    "audit_status": j.get("audit_status"),
                    "error_message": j.get("error_message"),
                }
                for j in jobs
            ],
        }

    def _rule_track_needs(self, rule_ids: List[str]) -> Tuple[bool, bool]:
        """根据 rule_id 判断审核是否需要文本轨 / 标注轨解析。"""
        need_text = False
        need_ann = False
        try:
            rules = self.gateway.list_rules()
        except Exception:  # noqa: BLE001
            rules = []
        by_id = {str(r.get("rule_id") or ""): r for r in rules}
        for rid in rule_ids:
            r = by_id.get(str(rid)) or {}
            rt = str(r.get("rule_type") or "").upper()
            if "TEXT" in rt:
                need_text = True
            if "ANNOTATION" in rt:
                need_ann = True
        return need_text, need_ann

    def _text_rule_ids(self, rule_ids: List[str]) -> List[str]:
        """只保留文本类规则（文本真值送审只喂 GT-E）。"""
        try:
            rules = self.gateway.list_rules()
        except Exception:  # noqa: BLE001
            rules = []
        by_id = {str(r.get("rule_id") or ""): r for r in rules}
        out: List[str] = []
        seen = set()
        for rid in rule_ids:
            sid = str(rid)
            r = by_id.get(sid) or {}
            if "TEXT" not in str(r.get("rule_type") or "").upper():
                continue
            if sid in seen:
                continue
            seen.add(sid)
            out.append(sid)
        return out

    def _annotation_rule_ids(self, rule_ids: List[str]) -> List[str]:
        """只保留标注类规则（标注真值送审）。"""
        try:
            rules = self.gateway.list_rules()
        except Exception:  # noqa: BLE001
            rules = []
        by_id = {str(r.get("rule_id") or ""): r for r in rules}
        out: List[str] = []
        seen = set()
        for rid in rule_ids:
            sid = str(rid)
            r = by_id.get(sid) or {}
            if "ANNOTATION" not in str(r.get("rule_type") or "").upper():
                continue
            if sid in seen:
                continue
            seen.add(sid)
            out.append(sid)
        return out

    @staticmethod
    def _collect_job_ids(create: Dict[str, Any]) -> List[str]:
        ids = []
        if create.get("job_id"):
            ids.append(str(create["job_id"]))
        for j in create.get("jobs") or []:
            jid = j.get("job_id")
            if jid and str(jid) not in ids:
                ids.append(str(jid))
        return ids

    @staticmethod
    def _pages_spec(drawing: Dict[str, Any]) -> str:
        pages = drawing.get("pages") or [1]
        if pages == "all" or pages == ["all"]:
            return "all"
        if isinstance(pages, list):
            return ",".join(str(int(p)) for p in pages)
        return str(pages)

    def _root(self, run_id: str) -> Path:
        return self.runs_dir / run_id

    def _read_manifest(self, root: Path) -> Optional[Dict[str, Any]]:
        p = root / "manifest.json"
        if not p.is_file():
            return None
        return json.loads(p.read_text(encoding="utf-8"))

    def _write_manifest(self, root: Path, man: Dict[str, Any]) -> None:
        man["updated_at"] = _utc_now()
        (root / "manifest.json").write_text(
            json.dumps(man, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def _set_status(self, run_id: str, status: str, error_message: str = "") -> None:
        root = self._root(run_id)
        with self._lock:
            man = self._read_manifest(root) or {}
            man["status"] = status
            if error_message:
                man["error_message"] = error_message
            # 终态落盘 finished_at，供 §7 Run 总耗时（每次终态刷新）
            if str(status).upper() in {"DONE", "PARTIAL", "FAILED"}:
                man["finished_at"] = _utc_now()
            self._write_manifest(root, man)

    def _patch_progress(self, run_id: str, **kwargs: Any) -> None:
        root = self._root(run_id)
        with self._lock:
            man = self._read_manifest(root) or {}
            prog = dict(man.get("progress") or {})
            prog.update({k: v for k, v in kwargs.items() if v is not None})
            man["progress"] = prog
            self._write_manifest(root, man)

    def _update_drawing(self, run_id: str, drawing_id: str, **kwargs: Any) -> None:
        root = self._root(run_id)
        with self._lock:
            man = self._read_manifest(root) or {}
            drawings = list(man.get("drawings") or [])
            for d in drawings:
                if str(d.get("drawing_id")) == drawing_id:
                    d.update({k: v for k, v in kwargs.items() if v is not None})
                    break
            man["drawings"] = drawings
            self._write_manifest(root, man)

    def _append_log(self, root: Path, line: str, *, dedupe: bool = False) -> None:
        log = root / "logs" / "run.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        msg = f"{_utc_now()} {line}"
        if dedupe and log.is_file():
            try:
                last = log.read_text(encoding="utf-8").strip().splitlines()[-1]
                if last.split(" ", 1)[-1] == line:
                    return
            except Exception:
                pass
        with log.open("a", encoding="utf-8") as f:
            f.write(msg + "\n")

    def _read_log_tail(self, root: Path, n: int = 200) -> str:
        log = root / "logs" / "run.log"
        if not log.is_file():
            return ""
        lines = log.read_text(encoding="utf-8").splitlines()
        return "\n".join(lines[-n:])
