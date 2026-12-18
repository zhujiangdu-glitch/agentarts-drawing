"""title_block item 按 property 过滤。"""

from __future__ import annotations

from pipeline_shared.text_rule_applicability import (
    PROPERTY_ALL,
    filter_title_block_rows_for_property,
    normalize_title_block_property,
    text_rule_property,
)


def test_filter_all_keeps_rows():
    rows = [{"label": "图号", "value": "A"}, {"label": "重量", "value": "1"}]
    assert filter_title_block_rows_for_property(rows, PROPERTY_ALL) == rows
    assert filter_title_block_rows_for_property(rows, "") == rows


def test_filter_specific_label():
    rows = [{"label": "图号", "value": "A"}, {"label": "重量", "value": "1"}]
    out = filter_title_block_rows_for_property(rows, "图号")
    assert len(out) == 1
    assert out[0]["label"] == "图号"


def test_filter_missing_label_synthesizes_null():
    rows = [{"label": "重量", "value": "1"}]
    out = filter_title_block_rows_for_property(rows, "图号")
    assert len(out) == 1
    assert out[0]["label"] == "图号"
    assert out[0]["value"] is None
    assert out[0].get("_synthetic_missing") is True


def test_text_area_header_only_is_empty_for_item():
    from pipeline_shared.text_rule_applicability import (
        text_area_content_rows,
        text_area_data_is_empty,
    )

    only_header = [{"_header_only": True, "_headers": ["标记", "处数"]}]
    assert text_area_data_is_empty(only_header) is True
    assert text_area_content_rows(only_header) == []

    with_row = [
        {"_header_only": True, "_headers": ["标记"]},
        {"标记": "A", "处数": "1"},
    ]
    assert text_area_data_is_empty(with_row) is False
    assert len(text_area_content_rows(with_row)) == 1


def test_text_rule_property_only_for_title_item():
    assert text_rule_property(
        {
            "text_audit_grain": "item",
            "target_area_or_class": "title_block",
            "property": "图号",
        }
    ) == "图号"
    assert text_rule_property(
        {
            "text_audit_grain": "item",
            "target_area_or_class": "bom",
            "property": "图号",
        }
    ) == ""
    assert text_rule_property(
        {
            "text_audit_grain": "area",
            "target_area_or_class": "title_block",
            "property": "图号",
        }
    ) == ""


def test_text_rule_property_additional_block_item():
    assert text_rule_property(
        {
            "text_audit_grain": "item",
            "review_area": "additional_block",
            "target_area_or_class": "additional_block",
            "property": "底图总号",
        }
    ) == "底图总号"
    assert text_rule_property(
        {
            "text_audit_grain": "item",
            "target_area_or_class": "additional_block",
            "property": "additional_block - 旧底图总号",
        }
    ) == "旧底图总号"
    assert text_rule_property(
        {
            "text_audit_grain": "item",
            "target_area_or_class": "additional_block",
            "property": "",
        }
    ) == PROPERTY_ALL


def test_normalize_title_block_property_whitelist():
    allowed = ["处数", "更改文件号"]
    assert (
        normalize_title_block_property(
            "处数",
            grain="item",
            target="title_block",
            allowed_fields=allowed,
        )
        == "处数"
    )
    assert (
        normalize_title_block_property(
            "revision_count",
            grain="item",
            target="title_block",
            allowed_fields=allowed,
        )
        == PROPERTY_ALL
    )
    assert (
        normalize_title_block_property(
            "",
            grain="item",
            target="title_block",
            allowed_fields=allowed,
        )
        == PROPERTY_ALL
    )
    assert (
        normalize_title_block_property(
            "处数",
            grain="area",
            target="title_block",
            allowed_fields=allowed,
        )
        == ""
    )
