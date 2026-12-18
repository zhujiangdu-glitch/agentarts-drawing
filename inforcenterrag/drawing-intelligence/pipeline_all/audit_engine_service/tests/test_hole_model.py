# -*- coding: utf-8 -*-
"""孔标注 HoleModel：raw_text 按行解析与旧版 steps 兼容。"""

from __future__ import annotations

import sys
from pathlib import Path

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from audit_engine_service.adapters.di_dimension_parse import parse_dimension_row
from audit_engine_service.dimension_models.enums import AttributeId
from audit_engine_service.dimension_models.hole import HoleModel
from audit_engine_service.dimension_models.hole_segments import (
    CylindricalCounterboreSegment,
    ThroughHoleSegment,
)
from audit_engine_service.dimension_models.registry import MODEL_REGISTRY


def _hole_params(raw_text: str, *, vlm_json: dict | None = None) -> dict:
    model = MODEL_REGISTRY[AttributeId.HOLE](
        index=1,
        raw_text=raw_text,
        raw_json=vlm_json,
        source="YOLO" if vlm_json else "OCR",
    )
    model.parse()
    assert model.parse_ok, model.parse_errors
    return model.business_fields()


def test_vlm_raw_text_multiline_counterbore_and_through():
    raw_text = "4×Φ6 H7\n⌴Φ10 ↧5\n完全贯穿"
    params = _hole_params(
        raw_text,
        vlm_json={"type": "hole", "raw_text": raw_text},
    )
    assert params["qty"] == 4
    assert params["segment_count"] == 3
    assert "through_hole" in params["feature_kinds"]
    assert "cylindrical_counterbore" in params["feature_kinds"]
    segs = params["segments"]
    assert segs[0]["segment_type"] == "through"
    assert segs[0]["diameter"] == 6.0
    cb = segs[1]
    assert cb["segment_type"] == "cylindrical_counterbore"
    assert cb["counterbore_diameter"] == 10.0
    assert cb["counterbore_depth"] == 5.0
    assert segs[2]["is_through"] is True


def test_vlm_raw_text_orphan_depth_line():
    raw_text = "4×Φ6 H7\n↧10"
    params = _hole_params(
        raw_text,
        vlm_json={"type": "hole", "raw_text": raw_text},
    )
    through = params["segments"][0]
    assert through["segment_type"] == "through"
    assert through["diameter"] == 6.0
    assert through["depth_value"] == 10.0


def test_legacy_vlm_steps_when_raw_text_missing():
    params = _hole_params(
        "",
        vlm_json={
            "type": "hole",
            "raw_text": "",
            "steps": [
                {
                    "modifier": "",
                    "specification": "4×Φ8",
                    "depth": "完全贯穿",
                }
            ],
        },
    )
    assert params["segment_count"] == 1
    assert params["segments"][0]["is_through"] is True


def test_ocr_compact_legacy_format():
    results = parse_dimension_row(
        {
            "index": 1,
            "source": "OCR",
            "content": "4-Φ6完全贯穿",
            "dimension_attribute_ids": ["hole"],
        }
    )
    assert results[0]["parse_ok"] is True
    segs = results[0]["params"]["segments"]
    assert segs[0]["diameter"] == 6.0
    assert segs[0]["is_through"] is True


def test_ocr_multiline_raw_text():
    raw = "M8-6H\n↧12\n4×Φ6.6\n完全贯穿"
    model = HoleModel(index=1, raw_text=raw, raw_json=None, source="OCR")
    model.parse()
    assert model.parse_ok
    assert model.segment_count == 3
    kinds = set(model.feature_kinds)
    assert "threaded_hole" in kinds
    assert "through_hole" in kinds


if __name__ == "__main__":
    test_vlm_raw_text_multiline_counterbore_and_through()
    test_vlm_raw_text_orphan_depth_line()
    test_legacy_vlm_steps_when_raw_text_missing()
    test_ocr_compact_legacy_format()
    test_ocr_multiline_raw_text()
    print("all ok")
