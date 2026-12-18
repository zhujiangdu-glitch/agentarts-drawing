"""DWG text_runs 归一化与样式优先级。"""

from __future__ import annotations

from text_extract_service.dwg_text.cell_enrich import cell_style_snapshot, styles_are_uniform
from text_extract_service.dwg_text.table_io import (
    _normalize_one_cell,
    normalize_text_runs,
    primary_font_from_text_runs,
    text_runs_are_mixed,
)


def test_normalize_text_runs_parses_pt_and_strips_null():
    runs = normalize_text_runs(
        [
            {
                "run_id": 0,
                "text": "技术要求:",
                "font": "SimSun\x00",
                "font_size": "14pt",
                "font_color": "#000000",
                "role": "AcDbMText",
            },
            {
                "run_id": 1,
                "text": "1.一般线性尺寸公差",
                "font": "SimSun",
                "font_size": "11pt",
                "font_color": "#000000",
            },
        ]
    )
    assert len(runs) == 2
    assert runs[0]["font"] == "SimSun"
    assert runs[0]["font_size"] == 14.0
    assert runs[1]["font_size"] == 11.0
    assert text_runs_are_mixed(runs) is True
    font, size, color = primary_font_from_text_runs(runs)
    assert font == "SimSun"
    assert size == 11.0  # 最长文本 run
    assert color == "#000000"


def test_normalize_one_cell_prefers_text_runs_over_outer_font():
    cell = {
        "text": "技术要求:\r\n1.一般线性尺寸公差按GB/T1804-m级;",
        "bbox": [10, 10, 100, 80],
        "font": {"family": "simsun.ttf\x00", "size_pt": "11", "color": "#FFFFFF"},
        "text_runs": [
            {
                "run_id": 0,
                "text": "技术要求:",
                "font": "SimSun\x00",
                "font_size": "14pt",
                "font_color": "#000000",
                "role": "AcDbMText",
            },
            {
                "run_id": 1,
                "text": "1.一般线性尺寸公差按GB/T1804-m级;",
                "font": "SimSun\x00",
                "font_size": "11pt",
                "font_color": "#000000",
                "role": "AcDbMText",
            },
        ],
    }
    norm = _normalize_one_cell(
        cell, unit="pdf_pt", page_index=0, table_index=0, default_cell_index=0,
    )
    assert norm is not None
    assert len(norm["text_runs"]) == 2
    assert norm["text_runs_mixed"] is True
    # 外层 size_pt=11 且 color 白；真值以最长 run（11pt 黑）为准
    assert norm["font_size"] == 11.0
    assert norm["font_color"] == "#000000"
    assert norm["font"] == "SimSun"


def test_cell_style_snapshot_marks_mixed_runs():
    cell = {
        "id": "0_11",
        "text": "技术要求:\n正文",
        "font": "Outer",
        "font_size": 99,
        "font_color": "#FFFFFF",
        "text_runs": [
            {"run_id": 0, "text": "技术要求:", "font": "SimSun", "font_size": 14.0, "font_color": "#000000"},
            {"run_id": 1, "text": "正文加长一些文本", "font": "SimSun", "font_size": 11.0, "font_color": "#000000"},
        ],
        "text_runs_mixed": True,
    }
    snap = cell_style_snapshot(cell, cell_id="0_11")
    assert snap["font_size"] == 11.0
    assert snap["font"] == "SimSun"
    assert snap["text_runs_mixed"] is True
    assert styles_are_uniform([snap]) is False
