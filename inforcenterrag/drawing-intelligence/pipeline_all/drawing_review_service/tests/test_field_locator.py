"""字段定位工具测试。"""

from drawing_review_service.parse.field_locator import locate_text_field


def test_locate_title_block_by_label():
    items = [
        {"label": "图号", "value": "A-001", "box_page_norm": [10, 20, 30, 40]},
    ]
    hit = locate_text_field("title_block", items, "图号")
    assert hit == (0, [10.0, 20.0, 30.0, 40.0])


def test_locate_technical_by_index_hint():
    items = [
        {"text": "1. 未注倒角。", "box_page_norm": [1, 2, 3, 4]},
        {"text": "2. 表面质量。", "box_page_norm": [5, 6, 7, 8]},
    ]
    hit = locate_text_field("technical_requirements", items, "第2条")
    assert hit == (1, [5.0, 6.0, 7.0, 8.0])


def test_locate_bom_by_serial_and_column():
    items = [
        {"序号": "17-4", "单重量": "", "总重量": "0.07", "box_page_norm": [1, 2, 3, 4]},
        {
            "序号": "17-5",
            "单重量": "0.45",
            "总重量": "1.35",
            "box_page_norm": [10, 20, 30, 40],
            "单重量_box_page_norm": [11, 21, 15, 25],
        },
    ]
    hit = locate_text_field("bom", items, "序号17-5 单重量")
    assert hit == (1, [11.0, 21.0, 15.0, 25.0])
    hit2 = locate_text_field("bom", items, "序号17-4")
    assert hit2 == (0, [1.0, 2.0, 3.0, 4.0])
