"""CAD text.json → Stage3 OCR 行坐标换算 / 字体回绑。"""

from __future__ import annotations

from text_extract_service.dwg_text.cad_as_ocr import (
    cells_to_ocr_payload_for_crop,
    enrich_kv_row_fonts_from_ocr_lines,
    enrich_merged_fonts_from_cad_ocr,
    pdf_bbox_to_page_px,
)


def test_pdf_bbox_to_page_px_flips_y():
    # page 100pt tall, scale=2 → 200px；底部一条 cell ymax=20 ymin=10
    box = pdf_bbox_to_page_px(
        [10, 10, 30, 20],
        page_h_pt=100.0,
        scale_x=2.0,
        scale_y=2.0,
    )
    assert box == [20.0, 160.0, 60.0, 180.0]


def test_cells_to_ocr_payload_filters_by_crop():
    cells = [
        {
            "text": "in",
            "cell_index": 1,
            "bbox_pdf": [10, 80, 20, 90],  # near top in pdf y-up → small y in px
        },
        {
            "text": "out",
            "cell_index": 2,
            "bbox_pdf": [10, 10, 20, 20],  # near bottom → large y in px
        },
    ]
    # page 100pt @ scale 1 → 100px；crop 只盖住上方
    crop_meta = {
        "crop_id": "table_00",
        "region_type": "table",
        "page_xyxy": [0, 0, 50, 40],
        "page_width": 100,
        "page_height": 100,
    }
    payload = cells_to_ocr_payload_for_crop(
        cells,
        crop_meta,
        page_h_pt=100.0,
        scale_x=1.0,
        scale_y=1.0,
    )
    assert payload["ocr_engine"] == "CAD"
    texts = [ln["text"] for ln in payload["lines"]]
    assert texts == ["in"]
    assert payload["lines"][0]["box_crop"] is not None
    # 须为千分比（与前端 normBoxToPixel 的 /1000 对齐），禁止 0~1
    bn = payload["lines"][0]["box_page_norm"]
    assert bn is not None and max(bn) > 2.0
    assert bn == [100.0, 100.0, 200.0, 200.0]  # pdf [10,80,20,90] → px y 10..20 on 100x100


def test_cells_to_ocr_payload_keeps_font_meta():
    cells = [
        {
            "text": "导向环",
            "cell_index": 1,
            "bbox_pdf": [10, 80, 20, 90],
            "font": "宋体",
            "font_size": 14.0,
            "font_color": "#00FF00",
        },
    ]
    crop_meta = {
        "crop_id": "table_00",
        "region_type": "table",
        "page_xyxy": [0, 0, 50, 40],
        "page_width": 100,
        "page_height": 100,
    }
    payload = cells_to_ocr_payload_for_crop(
        cells,
        crop_meta,
        page_h_pt=100.0,
        scale_x=1.0,
        scale_y=1.0,
    )
    ln = payload["lines"][0]
    assert ln["font"] == "宋体"
    assert ln["font_size"] == 14.0
    assert ln["font_color"] == "#00FF00"


def test_enrich_kv_row_fonts_from_ocr_lines():
    lines = [
        {"index": 0, "text": "图名", "font": "黑体", "font_size": 10, "font_color": "#000000"},
        {"index": 1, "text": "导向环", "font": "宋体", "font_size": 14, "font_color": "#00FF00"},
    ]
    row = {"label": "图名", "value": "导向环", "ocr_line_indices": [0, 1], "_source_crop": "table_00"}
    enrich_kv_row_fonts_from_ocr_lines(row, lines)
    assert row["label_font"] == "黑体"
    assert row["value_font"] == "宋体"
    assert row["value_font_size"] == 14
    assert row["value_font_color"] == "#00FF00"


def test_enrich_merged_fonts_from_cad_ocr():
    merged = {
        "title_block": [
            {"label": None, "value": "JW01", "_source_crop": "table_00"},
        ]
    }
    ocr = {
        "table_00": {
            "ocr_engine": "CAD",
            "lines": [
                {"index": 0, "text": "JW01", "font": "宋体", "font_size": 12, "font_color": "#123456"},
            ],
        }
    }
    assert enrich_merged_fonts_from_cad_ocr(merged, ocr)
    row = merged["title_block"][0]
    assert row.get("value_font") == "宋体" or row.get("font") == "宋体"
    assert row.get("value_font_size") == 12 or row.get("font_size") == 12


def test_enrich_label_font_via_indices_when_spaces_differ():
    """VLM「重量」/ CAD「重 量」：有 indices 时也要写 label_font（前端只读 label_font）。"""
    lines = [
        {"index": 19, "text": "重 量", "font": "宋体", "font_size": 7.0, "font_color": "#FFFFFF"},
        {
            "index": 23,
            "text": "江苏沃能高压\r\n电气有限公司",
            "font": "宋体",
            "font_size": 13.0,
            "font_color": "#FF0000",
        },
    ]
    row = {"label": "重量", "value": None, "ocr_line_indices": [19], "_source_crop": "table_00"}
    enrich_kv_row_fonts_from_ocr_lines(row, lines)
    assert row.get("label_font") == "宋体"
    assert row.get("label_font_size") == 7.0

    company = {
        "label": None,
        "value": "江苏沃能高压电气有限公司",
        "_source_crop": "table_00",
    }
    enrich_kv_row_fonts_from_ocr_lines(company, lines)
    assert company.get("value_font") == "宋体"
    assert company.get("value_font_color") == "#FF0000"
