# -*- coding: utf-8 -*-
"""标题栏字段名归一化匹配单测。"""

from __future__ import annotations

from audit_engine_service.audit.format_check import check_format_attribute
from audit_engine_service.audit.text_resolver import (
    normalize_property_key,
    resolve_text_field_rows,
    resolve_title_block_value,
)


def test_normalize_property_key_collapses_spaces():
    assert normalize_property_key("图 号") == "图号"
    assert normalize_property_key("图  号") == "图号"
    assert normalize_property_key("图号") == "图号"
    assert normalize_property_key("材 料") == "材料"


def test_resolve_title_block_spaced_label():
    text_areas = {
        "title_block": [
            {
                "label": "图 号",
                "value": "DCF-03-007",
                "value_font_size": 2.5,
                "value_font_color": "#0000FF",
            }
        ]
    }
    value, found = resolve_title_block_value(text_areas, "图号")
    assert found is True
    assert value == "DCF-03-007"

    rows = resolve_text_field_rows(text_areas, "title_block", "图号")
    assert len(rows) == 1


def test_format_font_size_rule_matches_spaced_label():
    text_areas = {
        "title_block": [
            {
                "label": "图 号",
                "value": "DCF-03-007",
                "value_font": "TXT",
                "value_font_size": 2.5,
                "value_font_color": "#0000FF",
            }
        ],
        "bom": [],
        "revisions": [],
    }
    rule = {
        "review_area": "title_block",
        "property": "图号",
        "property_label": "标题栏 - 图号",
        "attribute": "font_size",
        "operator": {"id": "eq", "label_zh": "等于"},
        "value": 2.5,
    }
    results = check_format_attribute(rule, text_areas)
    assert len(results) == 1
    assert results[0].passed is True
