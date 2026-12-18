# -*- coding: utf-8 -*-
"""孔标注 VLM schema：raw_text-only variant 校验。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from dimension_service.modules.vlm.schema import normalize_vlm_object


def _hole_schema() -> dict:
    cfg_path = _PIPELINE_ALL / "dimension_service" / "config" / "default.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return cfg["symbol_detection_vlm"]["vlm"]["output_schema"]["孔标注"]


def test_normalize_hole_raw_text_only():
    schema_map = {"孔标注": _hole_schema()}
    obj = {
        "type": "hole",
        "raw_text": "4×Φ6 H7\n⌴Φ10 ↧5\n完全贯穿",
    }
    out = normalize_vlm_object(obj, "孔标注", output_schema=schema_map)
    assert out is not None
    parsed = json.loads(out)
    assert parsed == {
        "type": "hole",
        "raw_text": "4×Φ6 H7\n⌴Φ10 ↧5\n完全贯穿",
    }


def test_normalize_hole_legacy_steps_still_valid():
    schema_map = {"孔标注": _hole_schema()}
    obj = {
        "type": "hole",
        "raw_text": "4×Φ6",
        "steps": [
            {"modifier": "", "specification": "4×Φ6", "depth": "完全贯穿"},
        ],
    }
    out = normalize_vlm_object(obj, "孔标注", output_schema=schema_map)
    assert out is not None
    parsed = json.loads(out)
    assert parsed["type"] == "hole"
    assert parsed["raw_text"] == "4×Φ6"


if __name__ == "__main__":
    test_normalize_hole_raw_text_only()
    test_normalize_hole_legacy_steps_still_valid()
    print("all ok")
