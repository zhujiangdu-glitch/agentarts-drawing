"""DWG 源图纸标注消费 pipeline。"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from dimension_service.config import PipelineConfig, load_config

from dimension_service.dwg_drawing.classify_adapter import apply_classification
from dimension_service.dwg_drawing.conflict_vlm import resolve_symbol_vlm_tasks
from dimension_service.dwg_drawing.detect_viz import save_layout_detection_viz, save_symbol_detection_viz
from dimension_service.dwg_drawing.ingest import ingest_json_page
from dimension_service.dwg_drawing.merge import filter_by_drawing_area, merge_symbol_with_cad
from dimension_service.dwg_drawing.model_client import detections_to_xyxy, layout_detect, symbol_detect
from dimension_service.dwg_drawing.ocr_supplement import run_ocr_supplement
from dimension_service.dwg_drawing.raster import apply_drawing_mask, pdf_page_count, rasterize_pdf_page
from dimension_service.dwg_drawing.settings import DEFAULT_CONFIG_SECTION, load_source_drawing_settings
from dimension_service.modules.ocr import OcrEngine, build_ocr_engine_config
from dimension_service.utils.drawing_parse_logging import get_drawing_parse_logger

logger = logging.getLogger(__name__)


@dataclass
class SourcePageResult:
    page_index: int
    image_path: str
    export_rows: List[Dict[str, Any]]
    stats: Dict[str, Any] = field(default_factory=dict)
    artifact_paths: Dict[str, str] = field(default_factory=dict)


@dataclass
class SourcePipelineResult:
    pdf_path: str
    json_path: str
    page_count: int
    pages: List[SourcePageResult]
    elapsed_sec: float = 0.0


# 兼容旧名
DwgPageResult = SourcePageResult
DwgPipelineResult = SourcePipelineResult


class SourceDrawingPipeline:
    """PDF + dimensions.json 标注消费（DWG / PRT 共用实现，配置段区分差异）。"""

    CONFIG_SECTION = DEFAULT_CONFIG_SECTION

    def __init__(self, cfg: Optional[PipelineConfig] = None) -> None:
        self._cfg = cfg or load_config()
        self._settings = load_source_drawing_settings(self._cfg, self.CONFIG_SECTION)
        self._ocr_engine: Optional[OcrEngine] = None

    def _get_ocr_engine(self) -> OcrEngine:
        if self._ocr_engine is None:
            self._ocr_engine = OcrEngine(build_ocr_engine_config(self._cfg.raw))
        return self._ocr_engine

    @property
    def settings(self):
        return self._settings

    def run(
        self,
        pdf_path: str | Path,
        json_path: str | Path,
        output_dir: str | Path,
        *,
        pages: Optional[List[int]] = None,
    ) -> SourcePipelineResult:
        t0 = time.perf_counter()
        pdf_path = Path(pdf_path).expanduser().resolve()
        json_path = Path(json_path).expanduser().resolve()
        out_root = Path(output_dir).expanduser().resolve()
        out_root.mkdir(parents=True, exist_ok=True)

        if not pdf_path.is_file():
            raise FileNotFoundError(f"PDF 不存在: {pdf_path}")
        if not json_path.is_file():
            raise FileNotFoundError(f"JSON 不存在: {json_path}")

        total_pages = pdf_page_count(pdf_path)
        page_list = pages or list(range(1, total_pages + 1))
        st = self._settings
        results: List[SourcePageResult] = []
        parse_log = get_drawing_parse_logger(self.CONFIG_SECTION)

        for page_1 in page_list:
            if page_1 < 1 or page_1 > total_pages:
                continue
            page_t0 = time.perf_counter()
            page_0 = page_1 - 1
            page_dir = out_root / f"page_{page_1:03d}"
            page_dir.mkdir(parents=True, exist_ok=True)
            page_png = page_dir / "page.png"
            masked_png = page_dir / "masked.png"
            layout_json_path = page_dir / "layout.json"
            symbol_json_path = page_dir / "symbol.json"
            layout_bbox_path = page_dir / st.viz_layout_bbox_name
            symbol_bbox_path = page_dir / st.viz_symbol_bbox_name
            artifact_paths: Dict[str, str] = {
                "page_png": str(page_png),
                "masked_png": str(masked_png),
                "layout_json": str(layout_json_path),
                "symbol_json": str(symbol_json_path),
            }
            timing: Dict[str, float] = {}

            t_raster = time.perf_counter()
            raster_result = rasterize_pdf_page(
                pdf_path, page_0, page_png, policy=st.raster_policy
            )
            w_px, h_px = raster_result.width_px, raster_result.height_px
            pdf_w, pdf_h = raster_result.pdf_width_pt, raster_result.pdf_height_pt
            raster_stats = raster_result.as_stats()
            timing["raster_sec"] = round(time.perf_counter() - t_raster, 3)
            parse_log.info(
                "raster page=%d target_dpi=%d effective_dpi=%.1f size=%dx%d cap=%s",
                page_1,
                raster_stats["target_dpi"],
                raster_stats["effective_dpi"],
                w_px,
                h_px,
                raster_stats["capped_by"],
            )

            t_ingest = time.perf_counter()
            cad_items, ingest_stats = ingest_json_page(
                json_path,
                page_0,
                pdf_width_pt=pdf_w,
                pdf_height_pt=pdf_h,
                image_width=w_px,
                image_height=h_px,
                max_bbox_area_ratio=st.max_bbox_area_ratio,
            )
            timing["ingest_sec"] = round(time.perf_counter() - t_ingest, 3)
            parse_log.info(
                "ingest page=%d pdf=%s json=%s raw=%s after_filter=%s elapsed=%.3fs",
                page_1,
                pdf_path.name,
                json_path.name,
                ingest_stats.get("raw_count"),
                ingest_stats.get("after_dedupe"),
                timing["ingest_sec"],
            )
            # 源框内部合并（同坐标 dedupe）已在 ingest 完成，须在 symbol 引入前结束

            t_layout = time.perf_counter()
            layout_outcome = layout_detect(
                st.model_api_base_url, str(page_png), conf=st.layout_conf
            )
            layout_raw = layout_outcome.detections
            timing["layout_sec"] = round(
                layout_outcome.elapsed_sec or (time.perf_counter() - t_layout), 3
            )
            layout_json_path.write_text(
                json.dumps(layout_raw, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            if st.viz_save_bbox:
                try:
                    bbox_path = save_layout_detection_viz(
                        page_png,
                        layout_raw,
                        layout_bbox_path,
                        line_width=st.viz_line_width,
                    )
                    artifact_paths["layout_bbox"] = bbox_path
                except Exception as e:
                    parse_log.warning(
                        "layout_bbox 落盘失败 page=%d path=%s err=%s",
                        page_1,
                        layout_bbox_path,
                        e,
                    )
            parse_log.info(
                "layout page=%d boxes=%d elapsed=%.3fs json=%s bbox=%s",
                page_1,
                len(layout_raw),
                timing["layout_sec"],
                layout_json_path,
                artifact_paths.get("layout_bbox", ""),
            )

            t_filter = time.perf_counter()
            cad_items, drawing_dropped = filter_by_drawing_area(
                cad_items,
                layout_raw,
                drawing_class=st.drawing_class,
                layout_conf=st.layout_conf,
                min_cover=st.drawing_keep_min_cover,
            )
            timing["drawing_filter_sec"] = round(time.perf_counter() - t_filter, 3)
            parse_log.info(
                "drawing_filter page=%d cad_in=%d dropped=%d layout_boxes=%d elapsed=%.3fs",
                page_1,
                len(cad_items) + drawing_dropped,
                drawing_dropped,
                len(layout_raw),
                timing["drawing_filter_sec"],
            )

            t_mask = time.perf_counter()
            apply_drawing_mask(
                page_png,
                masked_png,
                layout_raw,
                drawing_class=st.drawing_class,
                conf_min=st.layout_conf,
            )
            timing["mask_sec"] = round(time.perf_counter() - t_mask, 3)

            t_symbol = time.perf_counter()
            symbol_outcome = symbol_detect(
                st.model_api_base_url,
                str(masked_png),
                conf=st.symbol_conf,
                slice_enabled=st.symbol_slice_enabled,
            )
            symbol_raw = symbol_outcome.detections
            timing["symbol_sec"] = round(
                symbol_outcome.elapsed_sec or (time.perf_counter() - t_symbol), 3
            )
            symbol_json_path.write_text(
                json.dumps(symbol_raw, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            if st.viz_save_bbox:
                try:
                    bbox_path = save_symbol_detection_viz(
                        masked_png,
                        symbol_raw,
                        symbol_bbox_path,
                        line_width=st.viz_line_width,
                        font_size=st.viz_font_size,
                    )
                    artifact_paths["symbol_bbox"] = bbox_path
                except Exception as e:
                    parse_log.warning(
                        "symbol_bbox 落盘失败 page=%d path=%s err=%s",
                        page_1,
                        symbol_bbox_path,
                        e,
                    )
            parse_log.info(
                "symbol page=%d boxes=%d elapsed=%.3fs json=%s bbox=%s",
                page_1,
                len(symbol_raw),
                timing["symbol_sec"],
                symbol_json_path,
                artifact_paths.get("symbol_bbox", ""),
            )
            symbol_dets = detections_to_xyxy(symbol_raw)

            t_merge = time.perf_counter()
            unified, merge_stats, vlm_tasks = merge_symbol_with_cad(
                cad_items,
                symbol_dets,
                source_in_symbol_ratio=st.source_in_symbol_ratio,
                source_symbol_iou_ratio=st.source_symbol_iou_ratio,
                matched_bbox_source=st.matched_bbox_source,
                matched_text_source=st.matched_text_source,
                keep_symbol_only=st.keep_symbol_only,
                drop_unmatched_cad_types=st.drop_unmatched_cad_types,
                trust_cad_types=st.trust_cad_types,
                force_vlm_yolo_classes=st.force_vlm_yolo_classes,
            )
            timing["merge_sec"] = round(time.perf_counter() - t_merge, 3)
            parse_log.info(
                "merge page=%d cad=%d symbol=%d merged=%d cad_only=%d symbol_only=%d elapsed=%.3fs",
                page_1,
                merge_stats.get("cad_count"),
                merge_stats.get("symbol_count"),
                merge_stats.get("merged"),
                merge_stats.get("cad_only"),
                merge_stats.get("symbol_only"),
                timing["merge_sec"],
            )

            t_vlm = time.perf_counter()
            vlm_rows, vlm_stats = resolve_symbol_vlm_tasks(
                vlm_tasks,
                page_png,
                page_dir / "conflict_crops",
                self._cfg,
                conflict_vlm_enabled=st.conflict_vlm_enabled,
                discard_symbol_fallback=st.discard_symbol_fallback,
                results_json_path=page_dir / "conflict_vlm.json",
            )
            unified.extend(vlm_rows)
            merge_stats["vlm_tasks"] = vlm_stats
            timing["vlm_sec"] = round(
                float(vlm_stats.get("elapsed_sec") or 0.0) or (time.perf_counter() - t_vlm), 3
            )
            parse_log.info(
                "vlm page=%d attempted=%s resolved=%s discarded=%s fallback=%s elapsed=%.3fs",
                page_1,
                vlm_stats.get("vlm_attempted"),
                vlm_stats.get("vlm_resolved"),
                vlm_stats.get("symbol_discarded"),
                vlm_stats.get("symbol_fallback"),
                timing["vlm_sec"],
            )

            ocr_stats: dict = {}
            timing["ocr_sec"] = 0.0
            if st.ocr_enabled:
                t_ocr = time.perf_counter()
                ocr_input = masked_png if st.ocr_input == "masked" else page_png
                ocr_unified, ocr_stats = run_ocr_supplement(
                    masked_png=ocr_input,
                    page_dir=page_dir,
                    cad_items=cad_items,
                    unified=unified,
                    cfg=self._cfg,
                    ocr_engine=self._get_ocr_engine(),
                    ocr_filter_overlap_ratio=st.ocr_filter_overlap_ratio,
                    yolo_filter_overlap_ratio=st.yolo_filter_overlap_ratio,
                )
                unified.extend(ocr_unified)
                timing["ocr_sec"] = round(time.perf_counter() - t_ocr, 3)
                artifact_paths["ocr_raw"] = str(page_dir / "ocr_raw.json")
                artifact_paths["ocr_supplement"] = str(page_dir / "ocr_supplement.json")
                parse_log.info(
                    "ocr page=%d raw=%s supplement=%s dropped_cad=%s dropped_target=%s elapsed=%.3fs",
                    page_1,
                    ocr_stats.get("raw_count"),
                    ocr_stats.get("supplement_count"),
                    ocr_stats.get("dropped_cad_overlap"),
                    ocr_stats.get("dropped_target_overlap"),
                    timing["ocr_sec"],
                )

            t_classify = time.perf_counter()
            cls_dir = (
                getattr(self._cfg, "dimension_classify_config_dir", None)
                or getattr(self._cfg, "dimension_classify_pool_path", None)
                or None
            )
            export_rows = apply_classification(
                unified,
                filter_unclassified=st.filter_unclassified,
                config_dir=cls_dir,
            )
            timing["classify_sec"] = round(time.perf_counter() - t_classify, 3)
            for i, row in enumerate(export_rows, start=1):
                row.setdefault("index", i)
                row.setdefault("region", "drawing#1")
                row.setdefault("artifact_tag", "")
                row.setdefault("summary", row.get("content") or "")

            timing["page_total_sec"] = round(time.perf_counter() - page_t0, 3)
            stats = {
                "ingest": ingest_stats,
                "drawing_filter_dropped": drawing_dropped,
                "merge": merge_stats,
                "ocr": ocr_stats,
                "timing": timing,
                "export_count": len(export_rows),
                "image_width": w_px,
                "image_height": h_px,
                "raster": raster_stats,
                "coordinate": {"unit": "pixel", "origin": "top-left", "format": "xyxy"},
            }
            export_rows_path = page_dir / "export_rows.json"
            stats_path = page_dir / "stats.json"
            export_rows_path.write_text(
                json.dumps(export_rows, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            stats_path.write_text(
                json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            artifact_paths["export_rows"] = str(export_rows_path)
            artifact_paths["stats"] = str(stats_path)

            results.append(
                SourcePageResult(
                    page_index=page_1,
                    image_path=str(page_png),
                    export_rows=export_rows,
                    stats=stats,
                    artifact_paths=artifact_paths,
                )
            )
            logger.info(
                "%s 页完成 page=%d export_rows=%d merged=%d elapsed=%.2fs "
                "(layout=%.2fs symbol=%.2fs)",
                self.CONFIG_SECTION,
                page_1,
                len(export_rows),
                merge_stats.get("merged", 0),
                timing["page_total_sec"],
                timing["layout_sec"],
                timing["symbol_sec"],
            )
            parse_log.info(
                "export page=%d unified_in=%d export_rows=%d classify_filter=%s elapsed=%.3fs",
                page_1,
                len(unified),
                len(export_rows),
                st.filter_unclassified,
                timing["classify_sec"],
            )
            parse_log.info(
                "page_done page=%d total=%.3fs raster=%.3fs ingest=%.3fs layout=%.3fs "
                "symbol=%.3fs merge=%.3fs vlm=%.3fs classify=%.3fs",
                page_1,
                timing["page_total_sec"],
                timing["raster_sec"],
                timing["ingest_sec"],
                timing["layout_sec"],
                timing["symbol_sec"],
                timing["merge_sec"],
                timing["vlm_sec"],
                timing["classify_sec"],
            )

        elapsed = time.perf_counter() - t0
        return SourcePipelineResult(
            pdf_path=str(pdf_path),
            json_path=str(json_path),
            page_count=total_pages,
            pages=results,
            elapsed_sec=elapsed,
        )


class DwgDrawingPipeline(SourceDrawingPipeline):
    CONFIG_SECTION = DEFAULT_CONFIG_SECTION
