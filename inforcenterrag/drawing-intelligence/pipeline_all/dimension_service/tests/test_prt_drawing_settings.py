"""PRT / 共用源图纸配置加载测试。"""

from __future__ import annotations

from dimension_service.config import load_config
from dimension_service.dwg_drawing.settings import load_dwg_settings, load_source_drawing_settings
from dimension_service.prt_drawing.pipeline import PrtDrawingPipeline


def test_prt_settings_keep_symbol_only():
    cfg = load_config()
    prt = load_source_drawing_settings(cfg, "prt_drawing")
    dwg = load_dwg_settings(cfg)
    assert prt.config_section == "prt_drawing"
    assert prt.keep_symbol_only is True
    assert dwg.keep_symbol_only is False


def test_prt_pipeline_uses_prt_section():
    cfg = load_config()
    pipeline = PrtDrawingPipeline(cfg)
    assert pipeline.CONFIG_SECTION == "prt_drawing"
    assert pipeline.settings.config_section == "prt_drawing"
    assert pipeline.settings.keep_symbol_only is True


def test_prt_ocr_and_discard_symbol_fallback():
    cfg = load_config()
    prt = load_source_drawing_settings(cfg, "prt_drawing")
    dwg = load_dwg_settings(cfg)
    assert prt.ocr_enabled is True
    assert dwg.ocr_enabled is False
    assert prt.discard_symbol_fallback is True
    assert dwg.discard_symbol_fallback is False
    assert prt.ocr_filter_overlap_ratio == 0.5
