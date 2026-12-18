"""dimension_classify CAD 来源单元测试。"""

from __future__ import annotations

from dimension_service.modules.dimension_classify.classify import (
    classify_row_attributes,
    is_unclassified_row,
)
from dimension_service.dwg_drawing.classify_adapter import apply_classification, unified_to_export_row
from dimension_service.dwg_drawing.merge import UnifiedAnnotation


def test_cad_reference_dim_classifies_z108():
    row = {
        "source": "CAD",
        "class_name": "",
        "content": "(Z108)",
        "raw_text": "(Z108)",
        "type": "reference_dim",
        "cad_type": "reference_dim",
    }
    ids = classify_row_attributes(row)
    assert "reference_dimension" in ids
    assert not is_unclassified_row({"dimension_attribute_ids": ids})


def test_cad_linear_dimension_type():
    row = {
        "source": "CAD",
        "class_name": "linear_dimension",
        "content": "100",
        "raw_text": "100",
        "type": "linear_dimension",
    }
    ids = classify_row_attributes(row)
    assert "linear_dimension" in ids


def test_cad_dimension_with_tolerance_fields():
    row = {
        "source": "CAD",
        "class_name": "dimension",
        "content": "50±0.05",
        "raw_text": "50±0.05",
        "type": "dimension",
        "upper_val": "+0.05",
        "lower_val": "-0.05",
    }
    ids = classify_row_attributes(row)
    assert "dimension_tolerance" in ids


def test_pdf_ocr_regression_still_works():
    row = {
        "source": "OCR",
        "class_name": "",
        "content": "50±0.05",
    }
    ids = classify_row_attributes(row)
    assert "dimension_tolerance" in ids


def test_ocr_linear_dimension_min_max():
    for content in ("1min", "3.56min", "7max", "12.5MAX"):
        row = {"source": "OCR", "class_name": "", "content": content}
        ids = classify_row_attributes(row)
        assert "linear_dimension" in ids, content
        assert "unclassified" not in ids, content


def test_ocr_phi_max_still_diameter_not_linear_only():
    row = {"source": "OCR", "class_name": "", "content": "∅7max"}
    ids = classify_row_attributes(row)
    assert "diameter" in ids
    assert "linear_dimension" not in ids


def test_apply_classification_keeps_linear_min_max():
    ann = UnifiedAnnotation(
        bbox=[0, 0, 10, 10],
        content="3.56min",
        origin="ocr",
    )
    rows = apply_classification([ann], filter_unclassified=True)
    assert len(rows) == 1
    assert rows[0]["dimension_attribute_ids"] == ["linear_dimension"]


def test_apply_classification_filters_unclassified_unknown():
    ann = UnifiedAnnotation(
        bbox=[0, 0, 10, 10],
        content="???",
        origin="cad",
        cad_type="unknown",
    )
    rows = apply_classification([ann], filter_unclassified=True)
    assert rows == []


def test_merged_row_keeps_cad_type_for_classify():
    ann = UnifiedAnnotation(
        bbox=[0, 0, 50, 50],
        content="(Z108)",
        origin="merged",
        cad_type="reference_dim",
        symbol_label="参考尺寸",
        confidence=0.9,
    )
    row = unified_to_export_row(ann)
    assert row["source"] == "YOLO"
    assert row["type"] == "reference_dim"
    ids = classify_row_attributes(row)
    assert "reference_dimension" in ids
