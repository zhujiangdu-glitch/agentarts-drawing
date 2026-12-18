# -*- coding: utf-8 -*-
"""尺寸公差 VLM schema：raw_text-only variant 校验。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from dimension_service.modules.vlm.schema import normalize_vlm_object


def _dimension_schema() -> dict:
    cfg_path = _PIPELINE_ALL / "dimension_service" / "config" / "default.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return cfg["symbol_detection_vlm"]["vlm"]["output_schema"]["尺寸公差"]


def test_normalize_dimension_raw_text_only():
    schema_map = {"尺寸公差": _dimension_schema()}
    obj = {
        "type": "dimension",
        "raw_text": r"Φ300f7(^{-0.056}_{-0.108})",
    }
    out = normalize_vlm_object(obj, "尺寸公差", output_schema=schema_map)
    assert out is not None
    parsed = json.loads(out)
    assert parsed == {
        "type": "dimension",
        "raw_text": r"Φ300f7(^{-0.056}_{-0.108})",
    }


def test_normalize_dimension_strips_extra_structured_fields():
    schema_map = {"尺寸公差": _dimension_schema()}
    obj = {
        "type": "dimension",
        "raw_text": r"5^{+0.1}_{0}",
        "prefix": "WRONG",
        "base_value": "999",
        "upper_val": "+9",
        "lower_val": "-9",
        "fit_code": "H7",
    }
    out = normalize_vlm_object(obj, "尺寸公差", output_schema=schema_map)
    assert out is not None
    parsed = json.loads(out)
    assert parsed == {"type": "dimension", "raw_text": r"5^{+0.1}_{0}"}


def test_normalize_dimension_rejects_empty_raw_text():
    schema_map = {"尺寸公差": _dimension_schema()}
    obj = {"type": "dimension", "raw_text": ""}
    out = normalize_vlm_object(obj, "尺寸公差", output_schema=schema_map)
    assert out is None


if __name__ == "__main__":
    test_normalize_dimension_raw_text_only()
    test_normalize_dimension_strips_extra_structured_fields()
    test_normalize_dimension_rejects_empty_raw_text()
    print("all ok")
