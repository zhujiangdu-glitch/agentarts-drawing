"""标注解析全量真值包（扩展 LabelMe）→ 内部 GT-B/F/G + 审核用 AnnotationRecord。

同事交付格式：单文件混检测框 + OCR 框，带 recognition / attributes。
评测台只承接，不在此做子节点量化。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from eval_console_service.gt_instances import (
    OCR_REGION_LABELS,
    bbox_from_points,
    build_instances_from_gt_b,
    normalize_class_id,
)

# 上传后缀（最长优先，须先于 _annotation / _annotation_ocr）
ANNOTATION_PARSE_SUFFIX = "_annotation_parse"
ANNOTATION_PARSE_FILENAME = "annotation_parse.json"


def is_annotation_parse_labelme(data: Any) -> bool:
    """启发式：扩展 LabelMe 且含 recognition 或混有 OCR+检测类。"""
    if not isinstance(data, dict):
        return False
    shapes = data.get("shapes")
    if not isinstance(shapes, list) or not shapes:
        return False
    has_rec = False
    has_ocr = False
    has_det = False
    for s in shapes:
        if not isinstance(s, dict):
            continue
        label = str(s.get("label") or "").strip()
        if label in OCR_REGION_LABELS:
            has_ocr = True
        elif label:
            has_det = True
        if isinstance(s.get("recognition"), dict) and s.get("recognition"):
            has_rec = True
        if s.get("attributes") or s.get("attributes_zh"):
            has_rec = True
    return bool(has_rec) and (has_ocr or has_det)


def _content_from_recognition(rec: Any, *, is_ocr: bool) -> str:
    if not isinstance(rec, dict):
        return ""
    if is_ocr:
        return str(rec.get("text") or "").strip()
    for key in ("raw_text", "text", "letter", "name"):
        val = rec.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    return ""


def _attribute_ids(shape: Dict[str, Any], *, class_name: str) -> List[str]:
    raw = shape.get("attributes")
    ids: List[str] = []
    if isinstance(raw, list):
        for a in raw:
            sid = normalize_class_id(str(a or ""))
            if sid and sid not in ids:
                ids.append(sid)
    elif isinstance(raw, str) and raw.strip():
        sid = normalize_class_id(raw.strip())
        if sid:
            ids.append(sid)
    if not ids and class_name:
        mapped = normalize_class_id(class_name)
        if mapped:
            ids.append(mapped)
    return ids


def split_annotation_parse_pack(labelme: Dict[str, Any]) -> Dict[str, Any]:
    """拆全量包为检测 LabelMe、OCR 区、VLM 参数文档。"""
    shapes = [s for s in (labelme.get("shapes") or []) if isinstance(s, dict)]
    det_shapes: List[Dict[str, Any]] = []
    ocr_shapes: List[Dict[str, Any]] = []
    for s in shapes:
        label = str(s.get("label") or "").strip()
        if label in OCR_REGION_LABELS:
            ocr_shapes.append(s)
        else:
            det_shapes.append(s)

    base_meta = {
        k: labelme.get(k)
        for k in ("version", "flags", "imagePath", "imageData", "imageHeight", "imageWidth")
        if k in labelme
    }
    gt_b = {**base_meta, "shapes": copy.deepcopy(det_shapes)}
    ocr_regions: List[Dict[str, Any]] = []
    ocr_ann_rows: List[Dict[str, Any]] = []
    for i, s in enumerate(ocr_shapes):
        bbox = bbox_from_points(s.get("points"))
        if not bbox:
            continue
        rec = s.get("recognition") if isinstance(s.get("recognition"), dict) else {}
        text = _content_from_recognition(rec, is_ocr=True)
        rid = f"gt_ocr_{i:04d}"
        ocr_regions.append(
            {
                "gt_ocr_id": rid,
                "bbox": bbox,
                "label": "OCR",
                "content": text,
                "recognition": rec or {},
                "attributes": list(s.get("attributes") or []),
                "attributes_zh": str(s.get("attributes_zh") or ""),
                "layout_region": str(s.get("layout_region") or ""),
                "crop_name": str(s.get("crop_name") or ""),
                "checked": bool(s.get("checked", True)),
            }
        )
        ocr_ann_rows.append(
            {
                "annotation_id": rid,
                "source": "OCR",
                "class_name": "",
                "bbox": bbox,
                "region": str(s.get("layout_region") or ""),
                "content": text,
                "crop_path": "",
                "vlm_json": rec or None,
                "vlm_summary": text,
                "attribute_ids": _attribute_ids(s, class_name=""),
                "attributes_zh": str(s.get("attributes_zh") or ""),
                "crop_name": str(s.get("crop_name") or ""),
            }
        )

    vlm_rows: List[Dict[str, Any]] = []
    for i, s in enumerate(det_shapes):
        bbox = bbox_from_points(s.get("points"))
        if not bbox:
            continue
        label = str(s.get("label") or "").strip()
        rec = s.get("recognition") if isinstance(s.get("recognition"), dict) else {}
        content = _content_from_recognition(rec, is_ocr=False)
        aid = f"gt_ann_{i:04d}"
        attrs = _attribute_ids(s, class_name=label)
        vlm_rows.append(
            {
                "annotation_id": aid,
                "gt_ann_id": aid,
                "source": "YOLO",
                "class_name": label,
                "bbox": bbox,
                "region": str(s.get("layout_region") or ""),
                "content": content,
                "crop_path": "",
                "vlm_json": rec or None,
                "vlm_summary": content,
                "attribute_ids": attrs,
                "attributes_zh": str(s.get("attributes_zh") or ""),
                "crop_name": str(s.get("crop_name") or ""),
                "checked": bool(s.get("checked", True)),
            }
        )

    gt_f = {
        "format": "annotation_ocr_v1",
        "source": "annotation_parse",
        "annotations": ocr_ann_rows,
        "meta": {"imagePath": labelme.get("imagePath"), "n": len(ocr_ann_rows)},
    }
    gt_g = {
        "format": "annotation_vlm_v1",
        "source": "annotation_parse",
        "annotations": vlm_rows,
        "meta": {"imagePath": labelme.get("imagePath"), "n": len(vlm_rows)},
    }
    return {
        "gt_b": gt_b,
        "gt_f": gt_f,
        "gt_g": gt_g,
        "ocr_regions": ocr_regions,
        "det_n": len(det_shapes),
        "ocr_n": len(ocr_shapes),
        "summary": {
            "det_n": len(vlm_rows),
            "ocr_n": len(ocr_ann_rows),
            "shape_n": len(shapes),
        },
    }


def pack_to_unified_annotations(
    labelme: Dict[str, Any],
    *,
    image_path: str = "",
    crops_dir: Optional[Path] = None,
    materialize_crops: bool = True,
) -> List[Dict[str, Any]]:
    """全量包 → 审核用 annotations 字典列表（可写 crop_path）。"""
    split = split_annotation_parse_pack(labelme)
    rows: List[Dict[str, Any]] = []
    # 检测框优先（YOLO），再 OCR
    for row in list((split.get("gt_g") or {}).get("annotations") or []) + list(
        (split.get("gt_f") or {}).get("annotations") or []
    ):
        if not isinstance(row, dict):
            continue
        item = dict(row)
        item.pop("crop_name", None)
        item.pop("checked", None)
        item.pop("gt_ann_id", None)
        rows.append(item)

    if materialize_crops and image_path and crops_dir is not None:
        try:
            from drawing_review_service.parse.image_utils import save_bbox_crop
        except Exception:  # noqa: BLE001
            save_bbox_crop = None  # type: ignore
        if save_bbox_crop is not None and Path(image_path).is_file():
            crops_dir.mkdir(parents=True, exist_ok=True)
            for row in rows:
                bbox = row.get("bbox")
                aid = str(row.get("annotation_id") or "ann")
                if not (isinstance(bbox, (list, tuple)) and len(bbox) >= 4):
                    continue
                out = crops_dir / f"{aid}.png"
                try:
                    path = save_bbox_crop(image_path, list(bbox), out)
                except Exception:  # noqa: BLE001
                    path = ""
                if path:
                    row["crop_path"] = path
    return rows


def write_annotation_parse_bundle(
    gt_dir: Path,
    labelme: Dict[str, Any],
    *,
    drawing_id: str = "",
) -> Dict[str, Any]:
    """落盘 annotation_parse.json + annotations/ocr/vlm/instances。"""
    gt_dir.mkdir(parents=True, exist_ok=True)
    split = split_annotation_parse_pack(labelme)
    pack_path = gt_dir / ANNOTATION_PARSE_FILENAME
    pack_path.write_text(
        json.dumps(labelme, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    b_path = gt_dir / "annotations.json"
    b_path.write_text(
        json.dumps(split["gt_b"], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    f_path = gt_dir / "annotation_ocr.json"
    f_path.write_text(
        json.dumps(split["gt_f"], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    g_path = gt_dir / "annotation_vlm.json"
    g_path.write_text(
        json.dumps(split["gt_g"], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    ocr_path = gt_dir / "ocr_regions.json"
    ocr_path.write_text(
        json.dumps(
            {"regions": split["ocr_regions"], "meta": {"source": "annotation_parse"}},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    inst = build_instances_from_gt_b(
        split["gt_b"],
        drawing_id=drawing_id,
        ocr_regions=split["ocr_regions"],
    )
    # 把 recognition 细类写回 instances（便于 GT-G 展示）
    by_bbox = {
        tuple(round(float(x), 2) for x in (r.get("bbox") or [])[:4]): r
        for r in (split["gt_g"].get("annotations") or [])
        if isinstance(r, dict) and r.get("bbox")
    }
    for inst_row in inst.get("instances") or []:
        if not isinstance(inst_row, dict):
            continue
        bb = inst_row.get("bbox") or []
        key = tuple(round(float(x), 2) for x in bb[:4]) if len(bb) >= 4 else None
        hit = by_bbox.get(key) if key else None
        if not hit:
            continue
        if hit.get("vlm_json"):
            inst_row["vlm_json"] = hit.get("vlm_json")
        if hit.get("content"):
            inst_row["content"] = hit.get("content")
        if hit.get("attributes_zh"):
            inst_row["attributes_zh"] = hit.get("attributes_zh")
        if hit.get("attribute_ids"):
            inst_row["attribute_ids"] = list(hit.get("attribute_ids") or [])
    inst_path = gt_dir / "instances.json"
    inst_path.write_text(
        json.dumps(inst, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return {
        "gt": "ANN_PARSE",
        "path": str(pack_path),
        "paths": {
            "pack": str(pack_path),
            "B": str(b_path),
            "F": str(f_path),
            "G": str(g_path),
            "ocr_regions": str(ocr_path),
            "instances": str(inst_path),
        },
        "summary": split["summary"],
        "instances": inst.get("summary"),
    }


def load_annotation_parse_pack(gt_dir: Path) -> Optional[Dict[str, Any]]:
    p = Path(gt_dir) / ANNOTATION_PARSE_FILENAME
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    return data if isinstance(data, dict) else None


def annotations_for_oracle_audit(gt_dir: Path) -> List[Dict[str, Any]]:
    """从数据集 gt 目录还原送审用 annotations（不裁切，由 gateway 现裁）。"""
    pack = load_annotation_parse_pack(gt_dir)
    if pack:
        return pack_to_unified_annotations(pack, materialize_crops=False)
    # 回退：读已拆好的 F+G
    rows: List[Dict[str, Any]] = []
    for name in ("annotation_vlm.json", "annotation_ocr.json"):
        p = Path(gt_dir) / name
        if not p.is_file():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(data, dict):
            continue
        for row in data.get("annotations") or []:
            if isinstance(row, dict):
                item = dict(row)
                item.pop("crop_name", None)
                item.pop("checked", None)
                item.pop("gt_ann_id", None)
                rows.append(item)
    return rows


def has_annotation_parse_gt(gt_dir: Path) -> bool:
    if (Path(gt_dir) / ANNOTATION_PARSE_FILENAME).is_file():
        return True
    # 兼容：已有 B+G 且 G 标明来自 annotation_parse
    g = Path(gt_dir) / "annotation_vlm.json"
    b = Path(gt_dir) / "annotations.json"
    if not (g.is_file() and b.is_file()):
        return False
    try:
        data = json.loads(g.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return False
    return isinstance(data, dict) and str(data.get("source") or "") == "annotation_parse"
