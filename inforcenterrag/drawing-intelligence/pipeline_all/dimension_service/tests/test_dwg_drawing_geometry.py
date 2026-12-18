"""dwg_drawing 几何与合并单元测试（不加载模型）。"""

from __future__ import annotations

from dimension_service.dwg_drawing.geometry import cover_ratio, iou, pdf_bbox_to_pixel
from dimension_service.dwg_drawing.ingest import CadAnnotation
from dimension_service.dwg_drawing.merge import merge_symbol_with_cad


def test_pdf_bbox_to_pixel_top_left_origin():
    # PDF 左下原点：全页框 [0,0,w,h] → 像素应覆盖整图
    bbox_px = pdf_bbox_to_pixel(
        [0, 0, 100, 200],
        pdf_width_pt=100,
        pdf_height_pt=200,
        image_width=1000,
        image_height=2000,
    )
    assert bbox_px == [0.0, 0.0, 1000.0, 2000.0]


def test_cover_ratio_source_inside_symbol():
    inner = [10, 10, 20, 20]
    outer = [0, 0, 100, 100]
    assert cover_ratio(inner, outer) == 1.0


def test_iou_partial_overlap():
    a = [10, 10, 30, 30]
    b = [12, 12, 32, 32]
    inter = 18 * 18
    union = 400 + 400 - inter
    assert round(iou(a, b), 4) == round(inter / union, 4)


def test_merge_symbol_90_percent_rule():
    cad = CadAnnotation(bbox_px=[10, 10, 30, 30], page_index=0, cad_type="linear_dimension", raw_text="100")
    symbols = [{"xyxy": [0, 0, 50, 50], "label": "尺寸", "confidence": 0.9}]
    unified, stats, tasks = merge_symbol_with_cad(
        [cad],
        symbols,
        source_in_symbol_ratio=0.9,
        keep_symbol_only=False,
    )
    assert tasks == []
    assert stats["merged"] == 1
    assert len(unified) == 1
    assert unified[0].origin == "merged"
    assert unified[0].content == "100"
    assert unified[0].bbox == [0, 0, 50, 50]


def test_merge_drop_orphan_symbol_by_default():
    symbols = [{"xyxy": [0, 0, 50, 50], "label": "孔", "confidence": 0.8}]
    unified, stats, tasks = merge_symbol_with_cad(
        [],
        symbols,
        source_in_symbol_ratio=0.9,
        keep_symbol_only=False,
    )
    assert tasks == []
    assert stats["dropped_symbol"] == 1
    assert len(unified) == 0


def test_merge_keep_symbol_only_creates_vlm_task():
    symbols = [{"xyxy": [0, 0, 50, 50], "label": "孔标注", "confidence": 0.8}]
    unified, stats, tasks = merge_symbol_with_cad(
        [],
        symbols,
        source_in_symbol_ratio=0.9,
        keep_symbol_only=True,
    )
    assert stats["symbol_only"] == 1
    assert stats["symbol_only_vlm_tasks"] == 1
    assert stats["dropped_symbol"] == 0
    assert len(unified) == 0
    assert len(tasks) == 1
    assert tasks[0].task_kind == "symbol_only"
    assert tasks[0].cad_matches == []


def test_merge_drop_unmatched_cad_types_all_wildcard():
    cad = CadAnnotation(bbox_px=[200, 200, 220, 220], page_index=0, raw_text="x")
    symbols = [{"xyxy": [0, 0, 50, 50], "label": "孔", "confidence": 0.8}]
    unified, stats, tasks = merge_symbol_with_cad(
        [cad],
        symbols,
        source_in_symbol_ratio=0.9,
        keep_symbol_only=False,
        drop_unmatched_cad_types=frozenset({"*"}),
    )
    assert tasks == []
    assert stats["dropped_source"] == 1
    assert len(unified) == 0


def test_merge_iou_match_when_cover_below_threshold():
    cad = CadAnnotation(
        bbox_px=[10, 10, 30, 30],
        page_index=0,
        cad_type="roughness",
        raw_text="Ra1.6",
    )
    symbols = [{"xyxy": [12, 12, 32, 32], "label": "粗糙度", "confidence": 0.9}]
    unified, stats, tasks = merge_symbol_with_cad(
        [cad],
        symbols,
        source_in_symbol_ratio=0.9,
        source_symbol_iou_ratio=0.65,
        matched_bbox_source="cad",
        matched_text_source="cad",
        keep_symbol_only=True,
    )
    assert tasks == []
    assert stats["configured_match"] == 1
    assert stats["symbol_only"] == 0
    assert len(unified) == 1
    assert unified[0].bbox == [10, 10, 30, 30]
    assert unified[0].content == "Ra1.6"


def test_merge_iou_disabled_no_match_when_cover_low():
    cad = CadAnnotation(bbox_px=[10, 10, 30, 30], page_index=0, raw_text="Ra1.6")
    symbols = [{"xyxy": [12, 12, 32, 32], "label": "粗糙度", "confidence": 0.9}]
    unified, stats, tasks = merge_symbol_with_cad(
        [cad],
        symbols,
        source_in_symbol_ratio=0.9,
        source_symbol_iou_ratio=0.0,
        keep_symbol_only=True,
    )
    assert stats["configured_match"] == 0
    assert stats["cad_only"] == 1
    assert stats["symbol_only"] == 1
    assert len(unified) == 1
    assert len(tasks) == 1


def test_merge_drop_unmatched_cad_types_by_type():
    rough = CadAnnotation(
        bbox_px=[200, 200, 220, 220],
        page_index=0,
        cad_type="roughness",
        raw_text="Ra1.6",
    )
    dim = CadAnnotation(
        bbox_px=[300, 300, 320, 320],
        page_index=0,
        cad_type="linear_dimension",
        raw_text="100",
    )
    symbols = [{"xyxy": [0, 0, 50, 50], "label": "孔", "confidence": 0.8}]
    unified, stats, tasks = merge_symbol_with_cad(
        [rough, dim],
        symbols,
        source_in_symbol_ratio=0.9,
        keep_symbol_only=False,
        drop_unmatched_cad_types=frozenset({"roughness"}),
    )
    assert tasks == []
    assert stats["dropped_source"] == 1
    assert stats["cad_only"] == 1
    assert len(unified) == 1
    assert unified[0].content == "100"


def test_merge_iou_with_trust_cad_avoids_duplicate():
    cad = CadAnnotation(
        bbox_px=[10, 10, 30, 30],
        page_index=0,
        cad_type="roughness",
        raw_text="Ra3.2",
    )
    symbols = [{"xyxy": [12, 12, 32, 32], "label": "粗糙度", "confidence": 0.9}]
    unified, stats, tasks = merge_symbol_with_cad(
        [cad],
        symbols,
        source_in_symbol_ratio=0.9,
        source_symbol_iou_ratio=0.65,
        keep_symbol_only=True,
        trust_cad_types=frozenset({"roughness"}),
    )
    assert tasks == []
    assert stats["cad_trusted"] == 1
    assert stats["symbol_only"] == 0
    assert len(unified) == 1
    assert unified[0].origin == "cad"
