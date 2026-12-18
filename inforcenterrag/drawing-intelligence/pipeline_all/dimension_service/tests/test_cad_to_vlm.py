"""CAD → vlm_json 打包单元测试。"""

from __future__ import annotations

import json

from dimension_service.dwg_drawing.cad_to_vlm import (
    build_vlm_object_from_cad,
    build_vlm_object_from_export_row,
)
from dimension_service.dwg_drawing.classify_adapter import apply_classification, finalize_dwg_export_row
from dimension_service.dwg_drawing.merge import UnifiedAnnotation


def test_reference_dim_vlm_object():
    obj = build_vlm_object_from_cad(
        cad_type="reference_dim",
        raw_text="(Z108)",
        extras={"value": "Z108"},
    )
    assert obj is not None
    assert obj["type"] == "reference_dim"
    assert obj["raw_text"] == "(Z108)"
    assert obj["value"] == "Z108"


def test_linear_dimension_minimal_vlm_object():
    """CAD linear_dimension 不在 VLM schema 中 → 仅 type + raw_text。"""
    obj = build_vlm_object_from_cad(
        cad_type="linear_dimension",
        raw_text="41.4",
        extras={"layer": "0", "sourcetype": "AcDbRotatedDimension"},
    )
    assert obj == {"type": "linear_dimension", "raw_text": "41.4"}


def test_diameter_minimal_vlm_object():
    obj = build_vlm_object_from_cad(cad_type="diameter", raw_text="Φ30")
    assert obj == {"type": "diameter", "raw_text": "Φ30"}


def test_dimension_tolerance_vlm_object():
    obj = build_vlm_object_from_cad(
        cad_type="dimension",
        raw_text="93.5±0.15",
        extras={
            "base_value": 93.5,
            "upper_val": "+0.15",
            "lower_val": "-0.15",
            "prefix": "",
            "fit_code": "",
        },
    )
    assert obj == {"type": "dimension", "raw_text": "93.5±0.15"}


def test_dimension_vlm_object_raw_text_only():
    obj = build_vlm_object_from_cad(
        cad_type="dimension",
        raw_text="Φ42^{-0.025}_{-0.050}",
        extras={
            "prefix": "Φ",
            "base_value": 42.0,
            "upper_val": "-0.025",
            "lower_val": "-0.050",
        },
    )
    assert obj == {"type": "dimension", "raw_text": "Φ42^{-0.025}_{-0.050}"}


def test_gdt_vlm_object():
    obj = build_vlm_object_from_cad(
        cad_type="gdt",
        raw_text="⌖|Φ0.2|Y-Z",
        extras={"feature": "位置度", "tolerance": "Φ0.2", "datum": "Y-Z"},
    )
    assert obj is not None
    assert obj["type"] == "gdt"
    assert obj["feature"] == "位置度"
    assert obj["tolerance"] == "Φ0.2"
    assert obj["datum"] == "Y-Z"
    assert set(obj.keys()) == {"type", "raw_text", "feature", "tolerance", "datum"}


def test_finalize_strips_top_level_structured_fields():
    row = {
        "source": "CAD",
        "class_name": "reference_dim",
        "content": "(Z108)",
        "cad_type": "reference_dim",
        "type": "reference_dim",
        "raw_text": "(Z108)",
        "value": "Z108",
        "dimension_attribute_ids": ["reference_dimension"],
    }
    out = finalize_dwg_export_row(row)
    assert out["vlm_json"]
    parsed = json.loads(out["vlm_json"])
    assert parsed["type"] == "reference_dim"
    assert "raw_text" not in out
    assert "value" not in out
    assert "type" not in out
    assert out["content"] == "(Z108)"


def test_finalize_linear_dimension_empty_raw_text_uses_type_zh():
    row = {
        "source": "CAD",
        "class_name": "linear_dimension",
        "content": "",
        "cad_type": "linear_dimension",
        "type": "linear_dimension",
        "raw_text": "",
        "dimension_attribute_ids": ["linear_dimension"],
    }
    out = finalize_dwg_export_row(row)
    assert out["content"] == "尺寸数字"


def test_apply_classification_populates_vlm_json():
    ann = UnifiedAnnotation(
        bbox=[0, 0, 50, 50],
        content="(Z108)",
        origin="merged",
        cad_type="reference_dim",
        symbol_label="参考尺寸",
        confidence=0.9,
        extras={"value": "Z108"},
    )
    rows = apply_classification([ann], filter_unclassified=True)
    assert len(rows) == 1
    assert rows[0]["vlm_json"]
    assert "reference_dimension" in rows[0]["dimension_attribute_ids"]
    assert "raw_text" not in rows[0]
