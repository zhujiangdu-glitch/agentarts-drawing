# -*- coding: utf-8 -*-

from drawing_review_service.rules.nl_rule_parse.text_preflight_prompt import (
    build_text_preflight_user_prompt,
    normalize_text_audit_context,
)


def test_normalize_text_audit_context_area_default():
    g, p = normalize_text_audit_context("bom", "area", "图号")
    assert g == "area"
    assert p == ""


def test_normalize_text_audit_context_item_with_property():
    g, p = normalize_text_audit_context("title_block", "item", "图号")
    assert g == "item"
    assert p == "图号"


def test_normalize_text_audit_context_drawing_ignored():
    g, p = normalize_text_audit_context("drawing_area", "item", "x")
    assert g == "area"
    assert p == ""


def test_build_user_prompt_includes_grain_block():
    prompt = build_text_preflight_user_prompt(
        text="标题栏图号必须填写",
        review_area="title_block",
        area_label_zh="标题栏",
        text_audit_grain="item",
        text_audit_property="图号",
    )
    assert "text_audit_grain=item" in prompt
    assert "property=图号" in prompt
    assert "标题栏图号必须填写" in prompt
