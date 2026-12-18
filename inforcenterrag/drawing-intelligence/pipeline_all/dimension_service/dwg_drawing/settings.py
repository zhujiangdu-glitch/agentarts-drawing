"""加载源图纸标注消费配置（dwg_drawing / prt_drawing 等同结构）。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict

from dimension_service.config.loader import _SERVICE_ROOT
from dimension_service.dwg_drawing.merge_policy import as_label_set, as_type_set
from dimension_service.dwg_drawing.raster import RasterPolicy, raster_policy_from_mapping

DEFAULT_CONFIG_SECTION = "dwg_drawing"


@dataclass
class SourceDrawingSettings:
    config_section: str
    raw: Dict[str, Any]
    base_dir: Path
    model_api_base_url: str
    raster_dpi: int
    raster_policy: RasterPolicy
    max_bbox_area_ratio: float
    layout_conf: float
    drawing_class: str
    drawing_keep_min_cover: float
    symbol_conf: float
    symbol_slice_enabled: bool
    source_in_symbol_ratio: float
    source_symbol_iou_ratio: float
    matched_bbox_source: str
    matched_text_source: str
    keep_symbol_only: bool
    drop_unmatched_cad_types: frozenset[str]
    filter_unclassified: bool
    conflict_vlm_enabled: bool
    discard_symbol_fallback: bool
    force_vlm_yolo_classes: frozenset[str]
    trust_cad_types: frozenset[str]
    ocr_enabled: bool
    ocr_input: str
    ocr_filter_overlap_ratio: float
    yolo_filter_overlap_ratio: float
    viz_save_bbox: bool
    viz_layout_bbox_name: str
    viz_symbol_bbox_name: str
    viz_line_width: int
    viz_font_size: int


# 兼容旧名
DwgDrawingSettings = SourceDrawingSettings


def load_source_drawing_settings(cfg, section: str = DEFAULT_CONFIG_SECTION) -> SourceDrawingSettings:
    base_dir = Path(getattr(cfg, "base_dir", _SERVICE_ROOT))
    raw = dict((getattr(cfg, "raw", None) or {}).get(section) or {})
    filt = dict(raw.get("filter") or {})
    layout = dict(raw.get("layout") or {})
    symbol = dict(raw.get("symbol") or {})
    classify = dict(raw.get("classify") or {})
    conflict_vlm = dict(raw.get("conflict_vlm") or {})
    ocr_cfg = dict(raw.get("ocr") or {})
    model_api = dict(raw.get("model_api") or {})
    from pipeline_shared.ai_model_client import load_ai_model_service_url

    cfg_raw = getattr(cfg, "raw", None) or {}
    raster = dict(raw.get("raster") or {})
    merge_raw = dict((getattr(cfg, "raw", None) or {}).get("merge") or {})
    ocr_overlap = dict(ocr_cfg.get("overlap") or {})
    viz = dict(raw.get("visualization") or {})
    layout_viz = dict(((getattr(cfg, "raw", None) or {}).get("layout_detection") or {}).get("visualization") or {})
    symbol_viz = dict(
        (((getattr(cfg, "raw", None) or {}).get("symbol_detection_vlm") or {}).get("detection") or {}).get(
            "visualization"
        )
        or {}
    )
    raster_policy = raster_policy_from_mapping(raster)
    return SourceDrawingSettings(
        config_section=section,
        raw=raw,
        base_dir=base_dir,
        model_api_base_url=str(
            model_api.get("base_url") or load_ai_model_service_url(cfg_raw)
        ).rstrip("/"),
        raster_policy=raster_policy,
        raster_dpi=raster_policy.target_dpi,
        max_bbox_area_ratio=float(filt.get("max_bbox_area_ratio") or 0.45),
        layout_conf=float(layout.get("conf") or 0.5),
        drawing_class=str(layout.get("drawing_class") or "drawing").strip().lower(),
        drawing_keep_min_cover=float(layout.get("drawing_keep_min_cover") or 0.8),
        symbol_conf=float(symbol.get("conf") or 0.25),
        symbol_slice_enabled=bool(symbol.get("slice_enabled", True)),
        source_in_symbol_ratio=float(symbol.get("source_in_symbol_ratio") or 0.9),
        source_symbol_iou_ratio=float(symbol.get("source_symbol_iou_ratio") or 0.0),
        matched_bbox_source=str(symbol.get("matched_bbox_source") or "yolo").strip().lower(),
        matched_text_source=str(symbol.get("matched_text_source") or "cad").strip().lower(),
        keep_symbol_only=bool(symbol.get("keep_symbol_only", False)),
        drop_unmatched_cad_types=as_type_set(symbol.get("drop_unmatched_cad_types")),
        filter_unclassified=bool(classify.get("filter_unclassified", True)),
        conflict_vlm_enabled=bool(conflict_vlm.get("enabled", True)),
        discard_symbol_fallback=bool(conflict_vlm.get("discard_symbol_fallback", False)),
        force_vlm_yolo_classes=as_label_set(conflict_vlm.get("force_yolo_classes")),
        trust_cad_types=as_type_set(symbol.get("trust_cad_types")),
        ocr_enabled=bool(ocr_cfg.get("enabled", False)),
        ocr_input=str(ocr_cfg.get("input") or "masked").strip().lower(),
        ocr_filter_overlap_ratio=float(
            ocr_overlap.get("ocr_ratio")
            if ocr_overlap.get("ocr_ratio") is not None
            else merge_raw.get("ocr_filter_overlap_ratio", 0.5)
        ),
        yolo_filter_overlap_ratio=float(
            ocr_overlap.get("yolo_ratio")
            if ocr_overlap.get("yolo_ratio") is not None
            else merge_raw.get("yolo_filter_overlap_ratio", 0.5)
        ),
        viz_save_bbox=bool(viz.get("save_bbox", True)),
        viz_layout_bbox_name=str(viz.get("layout_bbox_name") or "layout_bbox.png"),
        viz_symbol_bbox_name=str(viz.get("symbol_bbox_name") or "symbol_bbox.png"),
        viz_line_width=int(viz.get("line_width") or layout_viz.get("line_width") or symbol_viz.get("line_width") or 2),
        viz_font_size=int(viz.get("font_size") or symbol_viz.get("font_size") or layout_viz.get("font_size") or 16),
    )


def load_dwg_settings(cfg) -> SourceDrawingSettings:
    return load_source_drawing_settings(cfg, DEFAULT_CONFIG_SECTION)
