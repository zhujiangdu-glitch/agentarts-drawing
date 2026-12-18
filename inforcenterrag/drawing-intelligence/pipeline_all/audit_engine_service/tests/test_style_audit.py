# -*- coding: utf-8 -*-
"""样式字段归一化与 resolve_row_style 单测。"""

from __future__ import annotations

from audit_engine_service.audit.format_check import check_format_attribute
from audit_engine_service.audit.style_normalize import (
    compare_color,
    compare_font,
    compare_font_size,
    normalize_color,
)
from audit_engine_service.audit.text_resolver import resolve_row_style


TITLE_BLOCK_SAMPLE = {
    "title_block": [
        {
            "label": "图号",
            "value": "BZJ-H-04",
            "value_font": "TXT",
            "value_font_size": 2.5,
            "value_font_color": "#0000FF",
            "label_font": "TXT",
            "label_font_size": 2.5,
            "label_font_color": "#FFFFFF",
        },
        {
            "label": "比例",
            "value": "1:1",
            "value_font": "TXT",
            "value_font_size": 2.4,
            "value_font_color": "#FFFFFF",
        },
    ],
    "bom": [
        {
            "序号": "1",
            "材料": "A6061",
            "_fonts": {
                "材料": {"font": "TXT", "font_size": 3.5, "font_color": "#000000"},
            },
        }
    ],
    "revisions": [],
}


def test_resolve_row_style_title_block_value_side():
    style = resolve_row_style(TITLE_BLOCK_SAMPLE, "title_block", "图号")
    assert style == {
        "font": "TXT",
        "font_size": 2.5,
        "color": "#0000FF",
    }


def test_resolve_row_style_table_column():
    style = resolve_row_style(TITLE_BLOCK_SAMPLE, "bom", "材料", row_index=0)
    assert style["font"] == "TXT"
    assert style["font_size"] == 3.5
    assert style["color"] == "#000000"


def test_format_font_size_pass_with_tolerance():
    rule = {
        "review_area": "title_block",
        "property": "图号",
        "property_label": "图号",
        "attribute": "font_size",
        "operator": {"id": "eq", "label_zh": "等于"},
        "value": 2.5,
    }
    results = check_format_attribute(rule, TITLE_BLOCK_SAMPLE)
    assert len(results) == 1
    assert results[0].passed is True


def test_format_font_size_fail():
    rule = {
        "review_area": "title_block",
        "property": "比例",
        "property_label": "比例",
        "attribute": "font_size",
        "operator": {"id": "eq", "label_zh": "等于"},
        "value": 2.5,
    }
    results = check_format_attribute(rule, TITLE_BLOCK_SAMPLE)
    assert len(results) == 1
    assert results[0].passed is False


def test_format_color_blue_from_hex():
    rule = {
        "review_area": "title_block",
        "property": "图号",
        "property_label": "图号",
        "attribute": "color",
        "operator": {"id": "eq", "label_zh": "等于"},
        "value": "#0000ff",
    }
    results = check_format_attribute(rule, TITLE_BLOCK_SAMPLE)
    assert len(results) == 1
    assert results[0].passed is True


def test_format_color_rgb_rule_matches_dwg_hex():
    rule = {
        "review_area": "title_block",
        "property": "图号",
        "property_label": "图号",
        "attribute": "color",
        "operator": {"id": "eq", "label_zh": "等于"},
        "value": "r=0,g=0,b=255",
    }
    results = check_format_attribute(rule, TITLE_BLOCK_SAMPLE)
    assert len(results) == 1
    assert results[0].passed is True


def test_normalize_and_compare_helpers():
    assert normalize_color("#0000FF") == "#0000ff"
    assert normalize_color("r=0,g=0,b=255") == "#0000ff"
    assert compare_font_size(2.48, 2.5, "eq") is True
    assert compare_font("TXT", "txt", "eq") is True
    assert compare_color("#0000FF", "r=0,g=0,b=255", "eq") is True
