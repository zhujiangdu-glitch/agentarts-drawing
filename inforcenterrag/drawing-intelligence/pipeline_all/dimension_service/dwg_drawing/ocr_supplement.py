"""OCR 补充：merge+VLM 之后、classify 之前，补 CAD/YOLO 均未覆盖的文本。"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from dimension_service.config import PipelineConfig, build_ocr_postprocess_config
from dimension_service.dwg_drawing.ingest import CadAnnotation
from dimension_service.dwg_drawing.merge import UnifiedAnnotation
from dimension_service.modules.ocr import OcrEngine, build_ocr_engine_config
from dimension_service.modules.result_export.merge import ocr_overlap_valid_targets
from dimension_service.schemas import OcrRow

logger = logging.getLogger(__name__)


def collect_valid_target_boxes(unified: Sequence[UnifiedAnnotation]) -> List[List[float]]:
    """目标检测有效框：origin=merged（1:1 合并或 VLM 成功）。"""
    return [list(map(float, ann.bbox)) for ann in unified if ann.origin == "merged"]


def collect_cad_reference_boxes(cad_items: Sequence[CadAnnotation]) -> List[List[float]]:
    return [list(map(float, c.bbox_px)) for c in cad_items]


def _ocr_row_dict(row: OcrRow) -> Dict[str, Any]:
    d = row.to_dict()
    d["xyxy"] = list(row.box)
    return d


def filter_ocr_supplement_rows(
    rows: Sequence[OcrRow],
    *,
    cad_boxes: Sequence[List[float]],
    target_boxes: Sequence[List[float]],
    ocr_filter_overlap_ratio: float,
    yolo_filter_overlap_ratio: float,
) -> tuple[List[Dict[str, Any]], Dict[str, int]]:
    """按 PDF 消费双比例逻辑，剔除与 CAD / 目标检测重叠的 OCR 行。"""
    kept: List[Dict[str, Any]] = []
    dropped_target = 0
    dropped_cad = 0
    dropped_empty = 0
    dropped_postprocess = 0

    for row in rows:
        if row.filtered:
            dropped_postprocess += 1
            continue
        text = (row.text or "").strip()
        if not text:
            dropped_empty += 1
            continue
        box = list(row.box)
        if ocr_overlap_valid_targets(
            box,
            target_boxes,
            ocr_ratio=ocr_filter_overlap_ratio,
            yolo_ratio=yolo_filter_overlap_ratio,
        ):
            dropped_target += 1
            continue
        if ocr_overlap_valid_targets(
            box,
            cad_boxes,
            ocr_ratio=ocr_filter_overlap_ratio,
            yolo_ratio=yolo_filter_overlap_ratio,
        ):
            dropped_cad += 1
            continue
        kept.append(_ocr_row_dict(row))

    return kept, {
        "dropped_target_overlap": dropped_target,
        "dropped_cad_overlap": dropped_cad,
        "dropped_empty": dropped_empty,
        "dropped_postprocess": dropped_postprocess,
        "supplement_count": len(kept),
    }


def supplement_rows_to_unified(rows: Sequence[Dict[str, Any]]) -> List[UnifiedAnnotation]:
    out: List[UnifiedAnnotation] = []
    for row in rows:
        xyxy = row.get("xyxy") or row.get("box") or []
        if len(xyxy) < 4:
            continue
        text = str(row.get("text") or "").strip()
        if not text:
            continue
        out.append(
            UnifiedAnnotation(
                bbox=list(map(float, xyxy)),
                content=text,
                origin="ocr",
                confidence=float(row.get("score") or 0),
                extras={"ocr_score": float(row.get("score") or 0)},
            )
        )
    return out


def run_ocr_supplement(
    *,
    masked_png: Path,
    page_dir: Path,
    cad_items: Sequence[CadAnnotation],
    unified: Sequence[UnifiedAnnotation],
    cfg: PipelineConfig,
    ocr_engine: Optional[OcrEngine] = None,
    ocr_filter_overlap_ratio: float,
    yolo_filter_overlap_ratio: float,
) -> tuple[List[UnifiedAnnotation], Dict[str, Any]]:
    """跑 OCR 并产出补充 unified 条目及落盘 JSON。"""
    page_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()

    engine = ocr_engine or OcrEngine(build_ocr_engine_config(cfg.raw))
    pp_cfg = build_ocr_postprocess_config(cfg)
    ocr_result = engine.run(
        str(masked_png.resolve()),
        postprocess_cfg=pp_cfg,
        save_dir=str(page_dir / "ocr_artifacts") if bool((cfg.raw.get("ocr") or {}).get("save_intermediate")) else None,
    )

    raw_rows: List[Dict[str, Any]] = []
    for row in ocr_result.rows:
        d = _ocr_row_dict(row)
        raw_rows.append(d)

    cad_boxes = collect_cad_reference_boxes(cad_items)
    target_boxes = collect_valid_target_boxes(unified)
    supplement_rows, filter_stats = filter_ocr_supplement_rows(
        ocr_result.rows,
        cad_boxes=cad_boxes,
        target_boxes=target_boxes,
        ocr_filter_overlap_ratio=ocr_filter_overlap_ratio,
        yolo_filter_overlap_ratio=yolo_filter_overlap_ratio,
    )

    raw_path = page_dir / "ocr_raw.json"
    supp_path = page_dir / "ocr_supplement.json"
    raw_path.write_text(json.dumps(raw_rows, ensure_ascii=False, indent=2), encoding="utf-8")
    supp_path.write_text(json.dumps(supplement_rows, ensure_ascii=False, indent=2), encoding="utf-8")

    stats: Dict[str, Any] = {
        "raw_count": len(raw_rows),
        "cad_reference_count": len(cad_boxes),
        "target_reference_count": len(target_boxes),
        "elapsed_sec": round(time.perf_counter() - t0, 3),
        **filter_stats,
        **(ocr_result.postprocess_report or {}),
    }
    logger.info(
        "OCR 补充完成 raw=%d supplement=%d target_ref=%d cad_ref=%d elapsed=%.2fs",
        stats["raw_count"],
        stats["supplement_count"],
        len(target_boxes),
        len(cad_boxes),
        stats["elapsed_sec"],
    )
    return supplement_rows_to_unified(supplement_rows), stats
