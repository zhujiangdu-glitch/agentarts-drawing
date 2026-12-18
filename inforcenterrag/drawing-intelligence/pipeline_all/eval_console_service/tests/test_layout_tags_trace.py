"""eval-console：版面全类展示与 table 打标页签组装。"""

from __future__ import annotations

from eval_console_service.runs import (
    PIPELINE_NODES,
    _merge_layout_pred_rows,
    _table_tag_items,
)


def test_pipeline_nodes_tag_before_ocr() -> None:
    ids = [n["id"] for n in PIPELINE_NODES]
    assert ids.index("layout") < ids.index("table_tags") < ids.index("text_ocr")


def test_merge_layout_keeps_drawing() -> None:
    coord_meta = {
        "crops": [
            {
                "crop_id": "table_00",
                "region_type": "table",
                "page_xyxy": [10, 10, 50, 50],
                "confidence": 0.9,
            }
        ]
    }
    layout_dets = {
        "detections": [
            {"class_name": "drawing", "xyxy": [0, 0, 200, 200], "confidence": 0.99},
            {"class_name": "table", "xyxy": [11, 11, 49, 49], "confidence": 0.97},
            {"class_name": "note", "xyxy": [60, 60, 80, 90], "confidence": 0.8},
        ]
    }
    rows = _merge_layout_pred_rows(coord_meta, layout_dets, (200, 200), (200, 200))
    classes = [str(r.get("class_name") or r.get("region_type")).lower() for r in rows]
    assert "drawing" in classes
    assert "table" in classes
    # table 来自裁片 id
    table_row = next(r for r in rows if str(r.get("id")) == "table_00")
    assert table_row["bbox"] == [10.0, 10.0, 50.0, 50.0]


def test_field_item_bbox_tightens_bom_row_via_ocr() -> None:
    """明细行：OCR 就近收紧，丢掉邻行同文案；不以偏高的 box_page_norm 为准。"""
    from eval_console_service.runs import _field_item_bbox

    page = {"width": 1000, "height": 2000}
    row = {
        "序号": "1",
        "名称": "角钢",
        "数量": "1",
        "材料": "Q235",
        # 故意给一个跨多行的坏框
        "box_page_norm": [100, 800, 800, 930],
        "_source_crop": "table_00",
    }
    ocr = {
        "table_00": {
            "lines": [
                {"index": 0, "text": "1", "box_page_norm": [100, 900, 120, 930]},
                {"index": 1, "text": "1", "box_page_norm": [100, 800, 120, 830]},
                {"index": 2, "text": "角钢", "box_page_norm": [200, 900, 400, 930]},
                {"index": 3, "text": "Q235", "box_page_norm": [500, 800, 600, 830]},
                {"index": 4, "text": "Q235", "box_page_norm": [500, 900, 600, 930]},
            ]
        }
    }
    bb = _field_item_bbox(row, page, {"table_00": [50.0, 700.0, 900.0, 1000.0]}, ocr_data=ocr)
    assert bb is not None
    # 应落在 y≈1800–1860 一带，高度接近单行，不应吃到 y800 的邻行
    assert bb[1] >= 1780
    assert bb[3] <= 1880
    assert (bb[3] - bb[1]) <= 120


def test_expand_bom_row_x_to_crop() -> None:
    from eval_console_service.runs import _expand_bbox_x_to_crop, _text_field_rows

    assert _expand_bbox_x_to_crop([10, 20, 30, 25], [0, 0, 100, 50]) == [0.0, 20.0, 100.0, 25.0]
    areas = {
        "bom": [
            {
                "序号": "1",
                "名称": "板",
                "box_page_norm": [200, 500, 400, 520],
                "_source_crop": "table_00",
            }
        ]
    }
    coord = {
        "page_size": {"width": 1000, "height": 1000},
        "crops": [{"crop_id": "table_00", "page_xyxy": [100.0, 400.0, 900.0, 800.0]}],
        "ocr_data": {},
    }
    rows = _text_field_rows(areas, coord)
    assert len(rows) == 1
    assert rows[0]["bbox"] == [100.0, 500.0, 900.0, 520.0]


def test_concat_ocr_indices_for_short_label() -> None:
    from eval_console_service.runs import _find_concat_ocr_indices_for_label

    lines = [
        {"index": 0, "text": "制", "box_page_norm": [1, 1, 2, 2]},
        {"index": 1, "text": "图", "box_page_norm": [3, 1, 4, 2]},
        {"index": 2, "text": "描", "box_page_norm": [1, 3, 2, 4]},
    ]
    assert _find_concat_ocr_indices_for_label("制图", lines, set()) == [0, 1]
    assert _find_concat_ocr_indices_for_label("制图", lines, {0}) == []


def test_concat_respects_left_to_right_order() -> None:
    """同行必须左→右；禁止把「页|第|页」拼成 第+左侧页。"""
    from eval_console_service.runs import _find_concat_ocr_indices_for_label, _find_sheet_page_ocr_indices

    lines = [
        {"index": 16, "text": "页", "box_page_norm": [884, 921, 895, 936]},
        {"index": 17, "text": "第", "box_page_norm": [934, 920, 943, 937]},
        {"index": 18, "text": "页", "box_page_norm": [957, 921, 966, 936]},
    ]
    assert _find_concat_ocr_indices_for_label("第页", lines, set(), prefer_bottom=True) == [17, 18]
    assert _find_sheet_page_ocr_indices("di", lines, set()) == [17, 18]


def test_title_prefer_lower_split_weight_over_bom_whole() -> None:
    """标题栏「重」「量」拆字 vs 明细整词「重量」：取偏下拼字。"""
    from eval_console_service.runs import _text_field_rows

    areas = {
        "title_block": [{"label": "重量", "value": "46", "_source_crop": "table_00"}],
    }
    coord = {
        "page_size": {"width": 1000, "height": 1000},
        "crops": [{"crop_id": "table_00", "page_xyxy": [500.0, 700.0, 980.0, 990.0]}],
        "ocr_data": {
            "table_00": {
                "lines": [
                    {"index": 1, "text": "重量", "box_page_norm": [870, 800, 901, 831]},  # 明细
                    {"index": 2, "text": "重", "box_page_norm": [910, 875, 922, 894]},
                    {"index": 3, "text": "量", "box_page_norm": [924, 875, 936, 894]},
                    {"index": 4, "text": "46", "box_page_norm": [910, 900, 930, 920]},
                ]
            }
        },
    }
    rows = _text_field_rows(areas, coord)
    bb = rows[0]["bbox"]
    assert bb is not None and bb[1] >= 870


def test_title_prefer_lower_and_exclude_rev_band() -> None:
    from eval_console_service.runs import _text_field_rows

    areas = {
        "title_block": [
            {"label": "数量", "value": None, "_source_crop": "table_00"},
            {"label": "日期", "value": None, "_source_crop": "table_00"},
            {"label": "第页", "value": None, "_source_crop": "table_00"},
        ],
        "revisions": [
            {
                "_header_only": True,
                "_headers": ["标记", "处数", "更改文件号", "签字", "日期"],
                "_source_crop": "table_00",
            }
        ],
    }
    coord = {
        "page_size": {"width": 1000, "height": 1000},
        "crops": [{"crop_id": "table_00", "page_xyxy": [500.0, 700.0, 980.0, 990.0]}],
        "ocr_data": {
            "table_00": {
                "lines": [
                    {"index": 1, "text": "数量", "box_page_norm": [750, 800, 774, 822]},  # 明细表头
                    {"index": 2, "text": "数量", "box_page_norm": [942, 876, 958, 894]},  # 标题栏
                    {"index": 3, "text": "标记处数", "box_page_norm": [560, 896, 594, 914]},
                    {"index": 4, "text": "更改文件号", "box_page_norm": [600, 896, 650, 914]},
                    {"index": 5, "text": "签字日期", "box_page_norm": [660, 896, 720, 914]},
                    {"index": 6, "text": "页", "box_page_norm": [884, 921, 895, 936]},
                    {"index": 7, "text": "第", "box_page_norm": [934, 920, 943, 937]},
                    {"index": 8, "text": "页", "box_page_norm": [957, 921, 966, 936]},
                    {"index": 9, "text": "日期", "box_page_norm": [640, 963, 658, 981]},  # 标题栏日期
                ]
            }
        },
    }
    rows = _text_field_rows(areas, coord)
    title = [r for r in rows if r.get("area") == "title_block"]
    by = {r["field_label"]: r for r in title}
    # 数量取偏下标题栏
    assert by["数量"]["bbox"][1] > 850
    # 日期避开变更表头带，落到标题栏日期
    assert by["日期"]["bbox"][1] > 950
    # 第页 = 第+右侧页
    assert by["第页"]["bbox"][0] >= 930


def test_revision_header_band_single_row() -> None:
    from eval_console_service.runs import _text_field_rows

    areas = {
        "revisions": [
            {
                "_header_only": True,
                "_headers": ["标记", "处数", "更改文件号", "签字", "日期"],
                "_source_crop": "table_00",
            }
        ]
    }
    coord = {
        "page_size": {"width": 1000, "height": 1000},
        "crops": [{"crop_id": "table_00", "page_xyxy": [100.0, 100.0, 500.0, 200.0]}],
        "ocr_data": {
            "table_00": {
                "lines": [
                    {"index": 0, "text": "标记处数", "box_page_norm": [120, 110, 200, 130]},
                    {"index": 1, "text": "更改文件号", "box_page_norm": [210, 110, 300, 130]},
                    {"index": 2, "text": "签字日期", "box_page_norm": [310, 110, 400, 130]},
                    # 标题栏误入的日期，不应并进表头带
                    {"index": 3, "text": "日期", "box_page_norm": [350, 180, 400, 195]},
                ]
            }
        },
    }
    rows = _text_field_rows(areas, coord)
    assert len(rows) == 1
    assert rows[0]["kind"] == "table_header_band"
    assert rows[0]["headers"] == ["标记", "处数", "更改文件号", "签字", "日期"]
    bb = rows[0]["bbox"]
    assert bb is not None
    assert bb[3] <= 140  # 未吃到 y=180 的日期


def test_additional_duplicate_date_labels_distinct_boxes() -> None:
    from eval_console_service.runs import _text_field_rows

    areas = {
        "additional_block": [
            {"label": "签字", "value": None, "_source_crop": "table_01"},
            {"label": "日期", "value": None, "_source_crop": "table_01", "box_page_norm": [25, 945, 56, 965]},
            {"label": "档案员", "value": None, "_source_crop": "table_01"},
            {"label": "日期", "value": None, "_source_crop": "table_01", "box_page_norm": [25, 945, 56, 965]},
        ]
    }
    coord = {
        "page_size": {"width": 248, "height": 1755},
        "crops": [{"crop_id": "table_01", "page_xyxy": [10.0, 1300.0, 150.0, 1700.0]}],
        "ocr_data": {
            "table_01": {
                "lines": [
                    {"index": 4, "text": "签字", "box_page_norm": [16, 878, 45, 898]},
                    {"index": 5, "text": "日期", "box_page_norm": [15, 912, 44, 932]},
                    {"index": 6, "text": "档案员", "box_page_norm": [6, 947, 28, 965]},
                    {"index": 7, "text": "日期", "box_page_norm": [25, 945, 56, 965]},
                ]
            }
        },
    }
    rows = _text_field_rows(areas, coord)
    dates = [r for r in rows if r.get("field_label") == "日期"]
    assert len(dates) == 2
    assert dates[0]["bbox"] != dates[1]["bbox"]
    assert dates[0]["bbox"][1] < dates[1]["bbox"][1]
    assert (dates[0]["bbox"][3] - dates[0]["bbox"][1]) < 80
    assert (dates[1]["bbox"][3] - dates[1]["bbox"][1]) < 80


def test_merge_layout_fallback_embedded_detections() -> None:
    coord_meta = {
        "crops": [],
        "layout_detections": {
            "detections": [
                {"class_name": "drawing", "xyxy": [1, 2, 3, 4], "confidence": 0.5},
            ]
        },
    }
    rows = _merge_layout_pred_rows(coord_meta, None, (10, 10), (10, 10))
    assert len(rows) == 1
    assert rows[0]["class_name"] == "drawing"


def test_table_tag_items() -> None:
    coord_meta = {
        "crop_tags": {"table_00": ["title_block", "bom"], "note_00": ["technical_requirements"]},
        "crops": [
            {
                "crop_id": "table_00",
                "region_type": "table",
                "page_xyxy": [0, 0, 10, 10],
                "ocr_skipped": False,
                "use_dual_panel": True,
            },
            {
                "crop_id": "note_00",
                "region_type": "note",
                "page_xyxy": [20, 20, 30, 30],
                "ocr_skipped": False,
            },
            {
                "crop_id": "drawing_x",
                "region_type": "drawing",
                "page_xyxy": [0, 0, 1, 1],
            },
        ],
    }
    rows = _table_tag_items(coord_meta)
    assert len(rows) == 2
    t0 = next(r for r in rows if r["id"] == "table_00")
    assert t0["tags"] == ["title_block", "bom"]
    assert t0["use_dual_panel"] is True
    n0 = next(r for r in rows if r["id"] == "note_00")
    assert n0["fixed_tag"] is True
