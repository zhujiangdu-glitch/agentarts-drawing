"""解析结果摘要（供前端展示）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

from drawing_review_service.models.schemas import TEXT_AREA_LABELS, UnifiedDrawingModel
from drawing_review_service.parse.annotation_source import resolve_annotation_display_source
from drawing_review_service.parse.page_orientation import build_orientation_summary
from drawing_review_service.parse.text_regions import compute_text_area_regions


def _load_text_coord_meta(artifacts: Dict[str, str]) -> Dict[str, Any]:
    meta_path = artifacts.get("text_coord_meta") or ""
    if meta_path and Path(meta_path).is_file():
        try:
            return json.loads(Path(meta_path).read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _annotation_item_for_api(ann) -> Dict[str, Any]:
    d = ann.to_dict()
    d["source"] = resolve_annotation_display_source(
        row_src=str(d.get("source") or ""),
        attribute_ids=d.get("attribute_ids"),
        class_name=str(d.get("class_name") or ""),
        crop_path=str(d.get("crop_path") or ""),
    )
    return d


def build_parse_summary(drawing: UnifiedDrawingModel) -> Dict[str, Any]:
    """从统一图纸模型生成前端展示用解析摘要。

    Args:
        drawing: 已解析的统一图纸模型（文本区、标注、parse_artifacts）。

    Returns:
        含 text_areas / annotations / page_size / orientation / artifacts 等的摘要字典。
    """
    ta = drawing.text_areas
    ann_by_attribute: Dict[str, int] = {}
    for a in drawing.annotations:
        for aid in a.attribute_ids or []:
            if aid == "unclassified":
                continue
            ann_by_attribute[aid] = ann_by_attribute.get(aid, 0) + 1

    from drawing_review_service.models.annotation_targets import annotation_target_label

    artifacts = drawing.parse_artifacts or {}
    coord_meta = _load_text_coord_meta(artifacts)
    page_size = coord_meta.get("page_size") or {}
    # CAD/PRT/DWG：无 OCR text_coord 时从 merged.json 补 page_size，供前端坐标换算兜底
    if not page_size:
        merged_path = artifacts.get("merged_json") or artifacts.get("text_merged_json") or ""
        if merged_path and Path(merged_path).is_file():
            try:
                merged = json.loads(Path(merged_path).read_text(encoding="utf-8"))
                ps = merged.get("page_size") or {}
                if isinstance(ps, dict) and ps.get("width") and ps.get("height"):
                    page_size = {"width": float(ps["width"]), "height": float(ps["height"])}
            except Exception:
                pass
    crops = coord_meta.get("crops") or []
    ta = drawing.text_areas
    text_area_regions = compute_text_area_regions(
        crops,
        page_size,
        title_block=ta.title_block,
        bom=ta.bom,
        revisions=ta.revisions,
        technical_requirements=ta.technical_requirements,
        additional_block=ta.additional_block,
    )

    orientation = build_orientation_summary(artifacts)

    return {
        "drawing_id": drawing.drawing_id,
        "image_path": drawing.image_path,
        "orientation": orientation,
        "page_size": page_size,
        "text_area_regions": text_area_regions,
        "text_coord": {
            "page_size": page_size,
            "crops": crops,
            "ocr_data": coord_meta.get("ocr_data") or {},
            "text_area_regions": text_area_regions,
        },
        "parse_artifacts": artifacts,
        "text_areas": {
            "title_block": {
                "label": TEXT_AREA_LABELS["title_block"],
                "count": len(ta.title_block),
                "items": ta.title_block,
            },
            "bom": {
                "label": TEXT_AREA_LABELS["bom"],
                "count": len(ta.bom),
                "items": ta.bom,
            },
            "revisions": {
                "label": TEXT_AREA_LABELS["revisions"],
                "count": len(ta.revisions),
                "items": ta.revisions,
            },
            "additional_block": {
                "label": TEXT_AREA_LABELS["additional_block"],
                "count": len(ta.additional_block),
                "items": ta.additional_block,
            },
            "technical_requirements": {
                "label": TEXT_AREA_LABELS["technical_requirements"],
                "count": len(ta.technical_requirements or []),
                "items": ta.technical_requirements,
            },
        },
        "annotations": {
            "total": len(drawing.annotations),
            "by_attribute": [
                {"attribute_id": k, "label": annotation_target_label(k), "count": v}
                for k, v in sorted(ann_by_attribute.items())
            ],
            "items": [_annotation_item_for_api(a) for a in drawing.annotations],
        },
        "artifacts": artifacts,
    }
