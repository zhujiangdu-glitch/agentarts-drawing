"""table 细化打标 / 分轮 / 条件双面板 单元测试。"""

from __future__ import annotations

from text_extract_service.pipeline.layout_ocr_vlm_pipeline import (
    TAG_ADDITIONAL,
    build_note_grounded_vlm_prompt,
    build_table_grounded_vlm_prompt,
    build_table_tag_vlm_prompt,
    coarse_tags_for_result,
    extract_passes_for_tags,
    finalize_vlm_result,
    needs_dual_panel,
    normalize_table_tags,
    resolve_stage4b_vlm_options,
    structure_extract_mode,
    table_tags_need_extract,
    tags_need_dual_panel,
)


def test_normalize_fine_tags_and_mutex() -> None:
    assert normalize_table_tags({"tags": ["title_block", "bom", "bom_body_only"]}) == [
        "title_block",
        "bom",
    ]
    assert normalize_table_tags({"tags": ["revisions", "revisions_header_only"]}) == [
        "revisions",
    ]
    assert normalize_table_tags(["明细续列"]) == ["bom_body_only"]
    assert normalize_table_tags({"tags": ["other", "title_block"]}) == ["title_block"]
    assert normalize_table_tags([]) == ["other"]
    # 废弃「明细仅表头」并入明细栏
    assert normalize_table_tags(["bom_header_only"]) == ["bom"]
    assert normalize_table_tags(["明细仅表头", "title_block"]) == ["bom", "title_block"]
    assert normalize_table_tags(["revisions_header_only"]) == ["revisions"]


def test_extract_passes_order() -> None:
    assert extract_passes_for_tags(["title_block", "bom", "revisions"]) == [
        "revisions",
        "bom",
        "title_block",
    ]
    assert extract_passes_for_tags(["bom_body_only", "title_block"]) == [
        "bom",
        "title_block",
    ]
    assert extract_passes_for_tags(["revisions_header_only"]) == ["revisions"]
    assert extract_passes_for_tags(["other"]) == []


def test_dual_panel_truth_table() -> None:
    assert tags_need_dual_panel(["revisions"]) is True
    assert tags_need_dual_panel(["bom"]) is True
    assert tags_need_dual_panel(["bom_body_only"]) is True
    assert tags_need_dual_panel(["title_block"]) is False
    assert tags_need_dual_panel(["revisions_header_only", "title_block"]) is False
    assert tags_need_dual_panel(normalize_table_tags(["revisions_header_only"])) is True
    assert tags_need_dual_panel(["title_block", "bom"]) is True


def test_needs_dual_panel_path_b_default(monkeypatch) -> None:
    """路径 B 默认关双面板；仅 PDF_USE_DUAL_PANEL=1 时按 tags 开启；note 恒 False。"""
    monkeypatch.delenv("PDF_USE_DUAL_PANEL", raising=False)
    assert needs_dual_panel(["bom"]) is False
    assert needs_dual_panel(["revisions"], region_type="table") is False

    monkeypatch.setenv("PDF_USE_DUAL_PANEL", "1")
    assert needs_dual_panel(["bom"]) is True
    assert needs_dual_panel(["title_block"]) is False
    assert needs_dual_panel(["bom"], region_type="note") is False

    monkeypatch.setenv("PDF_USE_DUAL_PANEL", "0")
    assert needs_dual_panel(["bom"]) is False


def test_prompt_panel_desc_follows_flag() -> None:
    crop = build_table_grounded_vlm_prompt(1, 1, [], {}, tags=["bom"], use_dual_panel=False)
    dual = build_table_grounded_vlm_prompt(1, 1, [], {}, tags=["bom"], use_dual_panel=True)
    assert "原图切图" in crop
    assert "双面板" not in crop
    assert "左栏「原图」" not in crop
    assert "双面板" in dual
    assert "左栏「原图」" in dual
    note = build_note_grounded_vlm_prompt(1, 1, [], {}, use_dual_panel=False)
    assert "原图切图" in note
    assert "左栏原图" not in note


def test_coarse_and_need_extract() -> None:
    assert coarse_tags_for_result(["bom_body_only", "title_block"]) == [
        "bom",
        "title_block",
    ]
    assert table_tags_need_extract(["bom"]) is True
    assert table_tags_need_extract(["other"]) is False


def test_additional_extract_prompt_covers_archive_and_sign() -> None:
    prompt = build_table_grounded_vlm_prompt(
        1, 1, [], {}, tags=["additional_block"], use_dual_panel=False
    )
    assert "additional_block" in prompt
    assert "借(通)用件登记" in prompt
    assert "禁止" in prompt and "title_block" in prompt
    assert "全部可见" in prompt or "不要漏行" in prompt
    assert normalize_table_tags(["附加栏"]) == ["additional_block"]
    assert normalize_table_tags(["additional_block", "other"]) == ["additional_block"]
    assert normalize_table_tags(["title_block", "additional_block"]) == ["title_block"]
    assert coarse_tags_for_result(["additional_block"]) == ["additional_block"]
    assert table_tags_need_extract(["additional_block"]) is True
    assert extract_passes_for_tags(["additional_block"]) == ["additional_block"]
    tag_prompt = build_table_tag_vlm_prompt(1, 1)
    assert "additional_block" in tag_prompt
    assert "附加栏" in tag_prompt
    extract_prompt = build_table_grounded_vlm_prompt(
        1, 1, [], {}, tags=["additional_block"], use_dual_panel=False
    )
    assert "additional_block" in extract_prompt
    out = finalize_vlm_result(
        {
            "additional_block": [
                {"label": "底图总号", "value": None, "ocr_line_indices": [1]}
            ]
        },
        [{"i": 1, "t": "底图总号", "b": [0, 0, 10, 10]}],
        100,
        100,
    )
    assert out["additional_block"][0]["label"] == "底图总号"
    assert TAG_ADDITIONAL == "additional_block"
    raw = {
        "title_block": [
            {
                "label": "图名",
                "value": "支架",
                "label_line_indices": [1, 2],
                "value_line_indices": [3],
            }
        ]
    }
    out = finalize_vlm_result(raw, [], 100, 100)
    row = out["title_block"][0]
    assert row["ocr_line_indices"] == [1, 2, 3]
    assert row["label_line_indices"] == [1, 2]
    assert row["value_line_indices"] == [3]


def test_structure_extract_mode_and_crop_only_prompt(monkeypatch) -> None:
    monkeypatch.delenv("PDF_STRUCTURE_EXTRACT_MODE", raising=False)
    assert structure_extract_mode() == "grounded"

    monkeypatch.setenv("PDF_STRUCTURE_EXTRACT_MODE", "crop_only")
    assert structure_extract_mode() == "crop_only"

    opts = resolve_stage4b_vlm_options(["bom"], region_type="table")
    assert opts["crop_only"] is True
    assert opts["use_dual_panel"] is False
    assert opts["vlm_image"] == "crop_only"

    table_prompt = build_table_grounded_vlm_prompt(
        1, 1, [{"index": 1, "text": "图号", "box_crop": [0, 0, 10, 10]}],
        {},
        tags=["title_block"],
        crop_only=True,
    )
    assert "OCR JSON（" not in table_prompt
    assert '"ocr_line_indices"' not in table_prompt
    assert "原图切图" in table_prompt
    assert "键值角色" in table_prompt
    assert "缺的是 k" in table_prompt
    assert "拆成两行" in table_prompt
    assert "固定 key" not in table_prompt
    assert "汉字排版空隙" in table_prompt or "撑格" in table_prompt
    assert "不要编" in table_prompt or "严禁臆造" in table_prompt

    note_prompt = build_note_grounded_vlm_prompt(1, 1, [], {}, crop_only=True)
    assert "OCR JSON（" not in note_prompt
    assert '"ocr_line_indices"' not in note_prompt
    assert "行内水平空隙" in note_prompt
    assert "字宽" in note_prompt
    note_g = build_note_grounded_vlm_prompt(1, 1, [], {}, crop_only=False)
    assert "行内水平空隙" in note_g


def test_finalize_crop_only_tech_ocr_match() -> None:
    ocr_lines = [
        {"index": 1, "text": "1. 未注倒角C1.0。", "box_page_norm": [10, 20, 90, 30]},
        {"index": 2, "text": "调质处理", "box_page_norm": [10, 40, 50, 50]},
        {"index": 3, "text": "HB215-255", "box_page_norm": [55, 40, 90, 50]},
    ]
    out = finalize_vlm_result(
        {"technical_requirements": [{"text": "1. 未注倒角C1.0。"}, {"text": "调质处理 HB215-255"}]},
        ocr_lines,
        1000,
        1000,
        crop_only=True,
    )
    tech = out["technical_requirements"]
    assert tech[0]["ocr_line_indices"] == [1]
    assert set(tech[1]["ocr_line_indices"]) == {2, 3}
    assert tech[0].get("box_page_norm") is not None
