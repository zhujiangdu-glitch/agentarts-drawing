"""OCR 补充过滤单元测试。"""

from __future__ import annotations

from dimension_service.dwg_drawing.ingest import CadAnnotation
from dimension_service.dwg_drawing.merge import UnifiedAnnotation
from dimension_service.dwg_drawing.ocr_supplement import (
    collect_cad_reference_boxes,
    collect_valid_target_boxes,
    filter_ocr_supplement_rows,
    supplement_rows_to_unified,
)
from dimension_service.schemas import OcrRow


def test_collect_valid_target_only_merged():
    unified = [
        UnifiedAnnotation(bbox=[0, 0, 10, 10], content="cad", origin="cad"),
        UnifiedAnnotation(bbox=[0, 0, 20, 20], content="sym", origin="symbol"),
        UnifiedAnnotation(bbox=[0, 0, 30, 30], content="m", origin="merged"),
    ]
    assert collect_valid_target_boxes(unified) == [[0.0, 0.0, 30.0, 30.0]]


def test_filter_ocr_drops_overlap_with_cad_and_target():
    cad = CadAnnotation(bbox_px=[0, 0, 100, 100], page_index=0, raw_text="CAD")
    target = UnifiedAnnotation(bbox=[200, 200, 300, 300], content="YOLO", origin="merged")
    rows = [
        OcrRow(text="inside cad", box=(10, 10, 20, 20), score=0.9),
        OcrRow(text="inside yolo", box=(210, 210, 220, 220), score=0.9),
        OcrRow(text="free", box=(500, 500, 600, 600), score=0.9),
        OcrRow(text="", box=(700, 700, 710, 710), score=0.9),
    ]
    kept, stats = filter_ocr_supplement_rows(
        rows,
        cad_boxes=collect_cad_reference_boxes([cad]),
        target_boxes=collect_valid_target_boxes([target]),
        ocr_filter_overlap_ratio=0.5,
        yolo_filter_overlap_ratio=0.5,
    )
    assert len(kept) == 1
    assert kept[0]["text"] == "free"
    assert stats["dropped_cad_overlap"] == 1
    assert stats["dropped_target_overlap"] == 1


def test_supplement_rows_to_unified():
    rows = [{"text": "2.6min", "xyxy": [1, 2, 3, 4], "score": 0.88}]
    out = supplement_rows_to_unified(rows)
    assert len(out) == 1
    assert out[0].origin == "ocr"
    assert out[0].content == "2.6min"
