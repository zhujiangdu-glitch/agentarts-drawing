# -*- coding: utf-8 -*-
"""焊缝符号 VLM schema：第一阶段 default variant（basic_symbol_above/below）校验。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from dimension_service.modules.vlm.schema import normalize_vlm_object


def _weld_schema() -> dict:
    cfg_path = _PIPELINE_ALL / "dimension_service" / "config" / "default.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return cfg["symbol_detection_vlm"]["vlm"]["output_schema"]["焊缝符号"]


def test_normalize_weld_basic_symbols():
    schema_map = {"焊缝符号": _weld_schema()}
    obj = {
        "type": "weld_symbol",
        "raw_text": "a5",
        "basic_symbol_above": "",
        "basic_symbol_below": "角焊缝",
    }
    out = normalize_vlm_object(obj, "焊缝符号", output_schema=schema_map)
    assert out is not None
    parsed = json.loads(out)
    assert parsed == {
        "type": "weld_symbol",
        "raw_text": "a5",
        "basic_symbol_above": "",
        "basic_symbol_below": "角焊缝",
    }


def test_normalize_weld_strips_extended_fields():
    schema_map = {"焊缝符号": _weld_schema()}
    obj = {
        "type": "weld_symbol",
        "raw_text": "",
        "basic_symbol_above": "V形焊缝",
        "basic_symbol_below": "",
        "reference_line_type": "solid_and_dashed",
        "auxiliary_symbol_above": "wrong",
    }
    out = normalize_vlm_object(obj, "焊缝符号", output_schema=schema_map)
    assert out is not None
    parsed = json.loads(out)
    assert parsed == {
        "type": "weld_symbol",
        "raw_text": "",
        "basic_symbol_above": "V形焊缝",
        "basic_symbol_below": "",
    }


def test_normalize_weld_rejects_empty_basic_symbols():
    schema_map = {"焊缝符号": _weld_schema()}
    obj = {
        "type": "weld_symbol",
        "raw_text": "only text",
        "basic_symbol_above": "",
        "basic_symbol_below": "",
    }
    out = normalize_vlm_object(obj, "焊缝符号", output_schema=schema_map)
    assert out is None
