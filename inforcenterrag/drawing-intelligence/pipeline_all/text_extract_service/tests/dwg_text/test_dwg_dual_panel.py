"""DWG 双面板渲染单测（无 VLM）。"""

from __future__ import annotations

from PIL import Image

from text_extract_service.dwg_text.structure_runner import (
    _normalize_title_rows,
    build_dwg_dual_panel,
    needs_dual_panel,
    render_dwg_id_panel,
    _build_type_prompt,
    TITLE_VLM_PROMPT,
    _resolve_font,
)


def test_build_dual_panel_size() -> None:
    crop = Image.new("RGB", (200, 100), (240, 240, 240))
    cells = [
        {
            "id": "0_0",
            "cell_index": 0,
            "text": "质量",
            "bbox_pdf": [10.0, 50.0, 40.0, 70.0],
        },
        {
            "id": "0_1",
            "cell_index": 1,
            "text": "weight",
            "bbox_pdf": [45.0, 50.0, 80.0, 70.0],
        },
        {
            "id": "0_2",
            "cell_index": 2,
            "text": "1.2",
            "bbox_pdf": [90.0, 50.0, 120.0, 70.0],
        },
    ]
    # crop_bounds 覆盖上述 pdf 框；page_h 与 scale 使映射落在图内
    crop_bounds = (0.0, 0.0, 200.0, 100.0)
    dual = build_dwg_dual_panel(
        crop,
        cells,
        crop_bounds,
        page_h=100.0,
        scale=1.0,
        gap_px=6,
    )
    assert dual.size == (200 * 2 + 6, 100)


def test_cjk_font_resolves_for_id_panel() -> None:
    font = _resolve_font(14)
    # 不应落到默认 bitmap 字体（中文会变豆腐）
    assert getattr(font, "path", None) or hasattr(font, "getname")
    crop_bounds = (0.0, 0.0, 200.0, 100.0)
    cells = [{
        "id": "0_0",
        "cell_index": 0,
        "text": "支架",
        "bbox_pdf": [20.0, 40.0, 80.0, 70.0],
    }]
    panel = render_dwg_id_panel(
        200, 100, cells, crop_bounds, page_h=100.0, scale=1.0,
    )
    assert panel.size == (200, 100)
    # 有墨迹（非纯白），说明中文已绘出而非空框
    extrema = panel.convert("L").getextrema()
    assert extrema[0] < 250


def test_build_type_prompt_focus_only_when_multi() -> None:
    multi = _build_type_prompt(
        TITLE_VLM_PROMPT,
        cells_json="[]",
        focus_type="标题栏",
        all_types=["标题栏", "变更栏"],
        use_dual_panel=True,
        tags=["title_block", "revisions"],
    )
    assert "本轮" in multi and "变更栏" in multi
    single = _build_type_prompt(
        TITLE_VLM_PROMPT,
        cells_json="[]",
        focus_type="标题栏",
        all_types=["标题栏"],
        use_dual_panel=False,
        tags=["title_block"],
    )
    assert "本轮" not in single
    assert "原切图" in single


def test_needs_dual_panel() -> None:
    """路径 B 默认关闭双面板；仅 DWG_USE_DUAL_PANEL=1 时按 tags 开启。"""
    import os

    os.environ.pop("DWG_USE_DUAL_PANEL", None)
    assert needs_dual_panel(tags=["title_block"]) is False
    assert needs_dual_panel(tags=["revisions"]) is False
    assert needs_dual_panel(tags=["bom"]) is False
    assert needs_dual_panel(["明细表"]) is False
    os.environ["DWG_USE_DUAL_PANEL"] = "1"
    try:
        assert needs_dual_panel(tags=["title_block", "revisions"]) is True
        assert needs_dual_panel(tags=["bom_header_only"]) is False
        assert needs_dual_panel(tags=["revisions"]) is True
        assert needs_dual_panel(tags=["bom"]) is True
        assert needs_dual_panel(tags=["bom_body_only"]) is True
        assert needs_dual_panel(["明细表"]) is True
    finally:
        os.environ.pop("DWG_USE_DUAL_PANEL", None)


def test_normalize_content_tags_mutex_and_alias() -> None:
    from text_extract_service.dwg_text.structure_runner import (
        normalize_content_tags,
        tags_to_display_labels,
        tags_to_table_types,
    )

    tags = normalize_content_tags({"tags": ["title_block", "revisions_header_only", "revisions"]})
    assert "revisions" in tags and "revisions_header_only" not in tags
    assert "title_block" in tags
    types = tags_to_table_types(tags)
    assert types == ["变更栏", "标题栏"]
    assert tags_to_display_labels(["title_block", "revisions_header_only"]) == [
        "标题栏", "变更栏",
    ]

    legacy = normalize_content_tags({"类型": ["标题栏", "变更栏"]})
    assert "title_block" in legacy and "revisions" in legacy

    cont = normalize_content_tags(["明细续列", "标题栏"])
    assert "bom_body_only" in cont and "title_block" in cont
    assert tags_to_table_types(cont) == ["明细表", "标题栏"]
    assert tags_to_display_labels(cont) == ["明细续列", "标题栏"]

    # 禁止：其它 + 其它标签 → 丢掉 other
    mixed_other = normalize_content_tags(["杂质", "标题栏"])
    assert mixed_other == ["title_block"]

    # 禁止：明细续列 + 明细栏 / 明细仅表头
    assert normalize_content_tags(["明细续列", "明细栏"]) == ["bom"]
    assert normalize_content_tags(["明细续列", "明细仅表头"]) == ["bom_body_only"]

    only_header = normalize_content_tags(["变更仅表头", "标题栏"])
    assert only_header == ["revisions", "title_block"]
    assert tags_to_display_labels(only_header) == ["变更栏", "标题栏"]


def test_tiny_cell_stays_spatial_not_top_left() -> None:
    """贴字小框（如页码「1」）应留在原位置，不能流到左上角。"""
    from text_extract_service.dwg_text.structure_runner import render_dwg_id_panel

    # crop 200x100, page_h=100, scale=1 → pdf==px relative to crop_bounds
    crop_bounds = (0.0, 0.0, 200.0, 100.0)
    cells = [{
        "id": "0_43",
        "cell_index": 43,
        "text": "1",
        # 宽约 3pt，旧逻辑会因 bw<8 丢到左上角
        "bbox_pdf": [150.0, 10.0, 153.0, 20.0],
    }]
    panel = render_dwg_id_panel(200, 100, cells, crop_bounds, page_h=100.0, scale=1.0)
    # 右下区域应有墨迹；左上 40x40 应接近纯白
    left_top = panel.crop((0, 0, 40, 40)).convert("L")
    right_area = panel.crop((140, 70, 200, 100)).convert("L")
    assert left_top.getextrema()[0] >= 250
    assert right_area.getextrema()[0] < 250


def test_normalize_title_rows_merges_label_ids() -> None:
    cells = {
        "0_12": {"id": "0_12", "text": "质量"},
        "0_13": {"id": "0_13", "text": "weight"},
        "0_14": {"id": "0_14", "text": "1.2"},
    }
    rows = _normalize_title_rows(
        [{
            "label": None,
            "value": None,
            "label_ids": ["12", "13"],
            "value_ids": ["14"],
            "cell_ids": [],
        }],
        cells,
        table_index=0,
    )
    assert rows[0]["label"] == "质量/weight"
    assert rows[0]["value"] == "1.2"
    assert set(rows[0]["cell_ids"]) == {"12", "13", "14"}


def test_normalize_title_drops_invented_label() -> None:
    """无 label_ids 时丢掉模型自造的 key（如「单位」）。"""
    cells = {
        "0_20": {"id": "0_20", "text": "泰州中兴数控机床厂"},
    }
    rows = _normalize_title_rows(
        [{
            "label": "单位",
            "value": "泰州中兴数控机床厂",
            "label_ids": [],
            "value_ids": ["20"],
            "cell_ids": ["20"],
        }],
        cells,
        table_index=0,
    )
    assert len(rows) == 1
    assert rows[0]["label"] is None
    assert rows[0]["value"] == "泰州中兴数控机床厂"


def test_refine_tags_demotes_forbidden_bom() -> None:
    from text_extract_service.dwg_text.structure_runner import _refine_tags_with_cell_hints

    cells = [
        {"text": "管口"},
        {"text": "规格"},
        {"text": "DN50"},
    ]
    assert _refine_tags_with_cell_hints(["bom", "title_block"], cells) == ["title_block"]

    bom_ok = [
        {"text": "序号"},
        {"text": "名称"},
        {"text": "数量"},
        {"text": "材料"},
    ]
    assert _refine_tags_with_cell_hints(["bom"], bom_ok) == ["bom"]

    # 续列无数量/材料字样：不因缺字降级
    assert _refine_tags_with_cell_hints(["bom_body_only"], [{"text": "1"}, {"text": "轴"}]) == [
        "bom_body_only"
    ]


def test_reconcile_tags_adds_bom_from_reason() -> None:
    from text_extract_service.dwg_text.structure_runner import _reconcile_tags_with_reason, normalize_content_tags

    tags = _reconcile_tags_with_reason(
        ["title_block", "revisions"],
        "左上明细表头完整且有2行数据，符合 bom 定义；右侧变更仅表头；含标题栏",
    )
    tags = normalize_content_tags(tags)
    assert "bom" in tags
    assert "title_block" in tags
    assert "revisions" in tags

    # 图1类措辞：符合`bom`定义 / 明细栏
    tags2 = normalize_content_tags(
        _reconcile_tags_with_reason(
            ["title_block", "revisions"],
            "其上方为明细栏，符合`bom`定义，有两行数据",
        )
    )
    assert "bom" in tags2


def test_reconcile_tags_mentions_revision_but_gate_needs_cells() -> None:
    from text_extract_service.dwg_text.structure_runner import (
        _reconcile_tags_with_reason,
        _apply_revision_header_cell_gate,
        normalize_content_tags,
    )

    tags = _reconcile_tags_with_reason(
        ["title_block", "bom"],
        "无独立变更栏数据行（变更栏仅表头空格，但未单独成区，未达 revisions 标准）",
    )
    assert "revisions" in tags
    # 仅有签名栏弱词 → 门控摘掉
    demoted = normalize_content_tags(
        _apply_revision_header_cell_gate(tags, [{"text": "签字"}, {"text": "日期"}, {"text": "设计"}])
    )
    assert "revisions" not in demoted
    assert "title_block" in demoted


def test_ensure_revision_header_from_cells() -> None:
    from text_extract_service.dwg_text.structure_runner import _ensure_revision_header_from_cells, normalize_content_tags

    cells = [
        {"text": "标记", "bbox_pdf": [10, 80, 30, 90]},
        {"text": "处数", "bbox_pdf": [35, 80, 55, 90]},
        {"text": "更改文件号", "bbox_pdf": [60, 80, 100, 90]},
        {"text": "签字", "bbox_pdf": [105, 80, 125, 90]},
        {"text": "日期", "bbox_pdf": [130, 80, 150, 90]},
        {"text": "图号", "bbox_pdf": [120, 20, 160, 40]},
    ]
    tags = normalize_content_tags(
        _ensure_revision_header_from_cells(["title_block"], cells)
    )
    assert "revisions" in tags


def test_revision_gate_drops_false_header_from_signature() -> None:
    from text_extract_service.dwg_text.structure_runner import _apply_revision_header_cell_gate, normalize_content_tags

    # 签名栏常见词，无「标记/处数/更改文件号」
    cells = [
        {"text": "设计", "bbox_pdf": [10, 10, 40, 20]},
        {"text": "签字", "bbox_pdf": [50, 10, 80, 20]},
        {"text": "日期", "bbox_pdf": [90, 10, 120, 20]},
    ]
    tags = normalize_content_tags(
        _apply_revision_header_cell_gate(
            ["title_block", "revisions"], cells
        )
    )
    assert tags == ["title_block"]


def test_filter_invented_revision_rows() -> None:
    from text_extract_service.dwg_text.structure_runner import _filter_invented_revision_rows

    invented = [{"标记": None, "处数": None, "_header_only": True, "cell_ids": ["0"]}]
    assert _filter_invented_revision_rows(invented, [{"text": "设计"}, {"text": "图号"}]) == []

    real_cells = [
        {"text": "标记", "bbox_pdf": [10, 80, 30, 90]},
        {"text": "处数", "bbox_pdf": [35, 80, 55, 90]},
        {"text": "更改文件号", "bbox_pdf": [60, 80, 100, 90]},
    ]
    assert _filter_invented_revision_rows(invented, real_cells) == invented


def test_rev_extra_forbids_invent_when_header_only() -> None:
    from text_extract_service.dwg_text.structure_runner import _rev_extra_for_tags

    text = _rev_extra_for_tags(["revisions"])
    assert "必须返回 []" in text
    assert "禁止编造" in text


def test_build_classify_prompt_includes_cells_and_business_rules() -> None:
    from text_extract_service.dwg_text.structure_runner import build_classify_prompt

    p = build_classify_prompt([{"text": "数量"}, {"text": "材料"}])
    assert "颠倒表" in p
    assert "管口表" in p
    assert "数量" in p
    assert "DWG cells" in p
    assert "tags 与理由必须一致" in p
    assert "标题栏区域左上方" in p
    assert "禁止" in p and "臆造" in p


def test_enrich_title_block_emits_per_cell_styles() -> None:
    from text_extract_service.dwg_text.cell_enrich import enrich_title_block

    cells = {
        "0_8": {"id": "0_8", "text": "S", "font": "simsun.ttc", "font_size": 90, "font_color": "#FFFFFF", "bbox_pdf": [10, 10, 20, 20]},
        "0_9": {"id": "0_9", "text": "A", "font": "simsun.ttc", "font_size": 120, "font_color": "#FF0000", "bbox_pdf": [20, 10, 30, 20]},
        "0_3": {"id": "0_3", "text": "图样标记", "font": "simsun.ttc", "font_size": 90, "font_color": "#FFFFFF", "bbox_pdf": [0, 10, 10, 20]},
    }
    rows = enrich_title_block(
        [{
            "label": "图样标记",
            "value": "S A",
            "label_ids": ["3"],
            "value_ids": ["8", "9"],
            "cell_ids": ["3", "8", "9"],
        }],
        cells,
        page_w=1000,
        page_h=1000,
        table_index=0,
    )
    assert rows[0]["value_font_size"] == 90  # 代表值=首 cell
    assert rows[0]["value_styles_uniform"] is False
    assert len(rows[0]["value_cell_styles"]) == 2
    assert rows[0]["value_cell_styles"][1]["font_size"] == 120
