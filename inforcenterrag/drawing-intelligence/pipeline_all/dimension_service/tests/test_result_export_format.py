"""类型中文名与导出行 content 单元测试。"""

from __future__ import annotations

import sys
from pathlib import Path

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from dimension_service.modules.result_export.format import (
    pdf_vlm_display_text,
    vlm_display_text,
    vlm_json_content_text,
)
from dimension_service.modules.result_export.type_labels import (
    build_type_label_zh_map,
    lookup_type_label_zh,
)


def test_type_label_map_includes_cad_and_vlm_aliases():
    label_map = build_type_label_zh_map()
    assert label_map["linear_dimension"] == "尺寸数字"
    assert label_map["gdt"] == "形位公差"
    assert label_map["dimension"] == "尺寸公差"
    assert label_map["reference_dim"] == "参考尺寸"
    assert label_map["孔标注"] == "孔标注"


def test_lookup_type_label_zh():
    assert lookup_type_label_zh("diameter") == "直径标注"
    assert lookup_type_label_zh("ted") == "理论正确尺寸"


def test_vlm_json_content_text_prefers_raw_text():
    vlm = {"type": "gdt", "raw_text": "⊕|0.05|A|B", "feature": "位置度"}
    assert vlm_json_content_text(vlm, "形位公差") == "⊕|0.05|A|B"


def test_vlm_json_content_text_falls_back_to_type_zh():
    vlm = {"type": "gdt", "raw_text": "", "feature": "位置度", "tolerance": "0.05"}
    assert vlm_json_content_text(vlm, "形位公差") == "形位公差"


def test_vlm_json_content_text_cad_linear_dimension():
    vlm = {"type": "linear_dimension", "raw_text": ""}
    assert vlm_json_content_text(vlm, "linear_dimension") == "尺寸数字"


def test_vlm_json_content_text_cad_with_raw_text():
    vlm = {"type": "linear_dimension", "raw_text": "41.4"}
    assert vlm_json_content_text(vlm) == "41.4"


def test_vlm_json_content_text_weld_ignores_raw_text():
    vlm = {
        "type": "weld_symbol",
        "raw_text": "a3",
        "basic_symbol_above": "角焊缝",
        "basic_symbol_below": "",
    }
    assert vlm_json_content_text(vlm, "焊缝符号") == "焊缝符号"


def test_pdf_vlm_display_text_alias():
    assert pdf_vlm_display_text({}, "孔标注") == "孔标注"


def test_vlm_display_text_still_uses_category_rules():
    vlm = {"type": "gdt", "raw_text": "", "feature": "位置度", "tolerance": "0.05", "datum": "A"}
    assert vlm_display_text(vlm, "形位公差") == "位置度 0.05 A"
