"""分类：统一走 dimension_classify（与 PDF 共用 matchers）；导出前打包 vlm_json。"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from dimension_service.modules.dimension_classify import classify_and_filter_export_rows
from dimension_service.modules.result_export.format import (
    format_detection_box,
    vlm_json_content_text,
    vlm_json_string,
)

from dimension_service.dwg_drawing.cad_to_vlm import (
    build_vlm_object_from_export_row,
    strip_structured_row_fields,
)
from dimension_service.dwg_drawing.merge import UnifiedAnnotation


def unified_to_export_row(ann: UnifiedAnnotation) -> Dict[str, Any]:
    xyxy = list(map(float, ann.bbox))
    is_unknown = (ann.cad_type or "").strip().lower() in {"", "unknown", "unk", "none"}
    if ann.origin == "symbol":
        source = "YOLO"
        class_name = ann.symbol_label
    elif ann.origin == "ocr":
        source = "OCR"
        class_name = ""
    elif ann.origin == "merged":
        source = "YOLO"
        class_name = ann.symbol_label or (ann.categories[0] if ann.categories else "")
    elif is_unknown:
        source = "CAD"
        class_name = ""
    else:
        source = "CAD"
        class_name = ann.cad_type or (ann.categories[0] if ann.categories else "")

    row: Dict[str, Any] = {
        "xyxy": xyxy,
        "source": source,
        "class_name": class_name,
        "content": (ann.content or "").strip(),
        "vlm_json": "",
        "detection_box": format_detection_box(xyxy),
        "summary": "",
        "confidence": float(ann.confidence or 0),
        "cad_categories": list(ann.categories),
        "cad_type": ann.cad_type,
        "symbol_label": ann.symbol_label,
        "merge_origin": ann.origin,
    }
    if ann.cad_type:
        row["type"] = ann.cad_type
    if ann.categories:
        row["category"] = ann.categories[0] if len(ann.categories) == 1 else ann.categories
    if ann.content:
        row.setdefault("raw_text", ann.content)
    prebuilt_vlm = str((ann.extras or {}).get("vlm_json") or "").strip()
    if prebuilt_vlm:
        row["vlm_json"] = prebuilt_vlm
        row["source"] = "YOLO"
        row["class_name"] = ann.symbol_label or row.get("class_name") or ""
    for key, val in (ann.extras or {}).items():
        if key in {"vlm_json", "vlm_summary", "conflict_resolved", "conflict_cad_count"}:
            continue
        if key not in row and val not in (None, ""):
            row[key] = val
    if (ann.extras or {}).get("conflict_resolved"):
        row["conflict_resolved"] = ann.extras["conflict_resolved"]
    return row


def finalize_dwg_export_row(
    row: Dict[str, Any],
    *,
    config_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """分类完成后：CAD 字段 → vlm_json，并清理顶层冗余结构化字段。"""
    class_name = str(row.get("class_name") or "")
    prebuilt = str(row.get("vlm_json") or "").strip()
    if prebuilt.startswith("{"):
        try:
            vlm_obj = json.loads(prebuilt)
        except json.JSONDecodeError:
            vlm_obj = None
        if isinstance(vlm_obj, dict):
            display = vlm_json_content_text(vlm_obj, class_name, config_dir=config_dir)
            if display:
                row["content"] = display
            row["summary"] = row.get("summary") or row.get("content") or ""
            return row
    vlm_obj = build_vlm_object_from_export_row(row)
    if vlm_obj:
        row["vlm_json"] = vlm_json_string(vlm_obj)
        display = vlm_json_content_text(vlm_obj, class_name, config_dir=config_dir)
        if display:
            row["content"] = display
        strip_structured_row_fields(row)
    return row


def apply_classification(
    unified: List[UnifiedAnnotation],
    *,
    filter_unclassified: bool,
    config_dir: Optional[str] = None,
) -> List[Dict[str, Any]]:
    rows = [unified_to_export_row(ann) for ann in unified]
    rows = classify_and_filter_export_rows(
        rows,
        config_dir=config_dir,
        filter_unclassified=filter_unclassified,
    )
    return [finalize_dwg_export_row(row, config_dir=config_dir) for row in rows]

