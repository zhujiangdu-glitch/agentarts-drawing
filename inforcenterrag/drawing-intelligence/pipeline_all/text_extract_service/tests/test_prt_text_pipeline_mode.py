"""PRT 文本轨：默认 text_coord，legacy_structure 可切换；规则通路代码仍保留。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from text_extract_service.prt_text.pipeline import (
    PrtTextConfig,
    _normalize_pipeline_mode,
    prt_text_config_from_service_cfg,
    run_prt_text_extract,
)
from text_extract_service.prt_text.table_io import cells_have_row_col


def test_normalize_pipeline_mode():
    assert _normalize_pipeline_mode("text_coord") == "text_coord"
    assert _normalize_pipeline_mode("legacy_structure") == "legacy_structure"
    assert _normalize_pipeline_mode("structure") == "legacy_structure"
    assert _normalize_pipeline_mode("") == "text_coord"


def test_config_default_is_text_coord():
    cfg = prt_text_config_from_service_cfg(SimpleNamespace(raw={}))
    assert cfg.pipeline == "text_coord"
    assert cfg.tech_requirements_source == "off"


def test_config_legacy_default_tech_pdf():
    cfg = prt_text_config_from_service_cfg(
        SimpleNamespace(raw={"prt_text": {"pipeline": "legacy_structure"}})
    )
    assert cfg.pipeline == "legacy_structure"
    assert cfg.tech_requirements_source == "pdf"


def test_config_legacy_from_yaml_and_env(monkeypatch):
    cfg = prt_text_config_from_service_cfg(
        SimpleNamespace(raw={"prt_text": {"pipeline": "legacy_structure"}})
    )
    assert cfg.pipeline == "legacy_structure"
    monkeypatch.setenv("PRT_TEXT_PIPELINE", "text_coord")
    cfg2 = prt_text_config_from_service_cfg(
        SimpleNamespace(raw={"prt_text": {"pipeline": "legacy_structure"}})
    )
    assert cfg2.pipeline == "text_coord"


def test_sample_table_json_has_row_col():
    # .../pipeline_all/text_extract_service/tests → drawing-intelligence/
    sample = (
        Path(__file__).resolve().parents[3]
        / "tmp"
        / "prt_cad_rowcol_probe"
        / "210300241_s_210300241-008-dwg1_Table.json"
    )
    if not sample.is_file():
        pytest.skip(f"缺少样例 {sample}")
    raw = json.loads(sample.read_text(encoding="utf-8"))
    tables = (raw.get("pages") or [{}])[0].get("tables") or []
    cells = (tables[0].get("cells") if tables else []) or []
    assert cells_have_row_col(cells) is True


def test_run_prt_text_coord_delegates(tmp_path, monkeypatch):
    pdf = tmp_path / "d.pdf"
    js = tmp_path / "t.json"
    pdf.write_bytes(b"%PDF-1.4")
    js.write_text(
        json.dumps(
            {
                "pages": [
                    {
                        "page_index": 0,
                        "cells": [
                            {
                                "bbox": [0, 0, 10, 10],
                                "text": "A",
                                "font": {"family": "x", "size_pt": 3},
                            }
                        ],
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    called = {}

    def _fake_run_text_extract(service_cfg, pdf_path, output_dir, **kwargs):
        called["cad"] = kwargs.get("cad_text_json_path")
        called["dpi"] = kwargs.get("raster_dpi")
        called["force_paddle"] = kwargs.get("cad_ocr_force_paddle_regions")
        out = Path(output_dir)
        page = out / "text_coord" / "page_001" / "final"
        page.mkdir(parents=True, exist_ok=True)
        merged = page / "merged.json"
        merged.write_text(
            json.dumps(
                {
                    "title_block": [{"label": "图号", "value": "X"}],
                    "bom": [],
                    "revisions": [],
                    "technical_requirements": [],
                    "additional_block": [],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return {
            "status": "ok",
            "artifacts": {"text_merged_json": str(merged)},
            "text_areas": None,
        }

    monkeypatch.setattr(
        "text_extract_service.pipeline.runner.run_text_extract",
        _fake_run_text_extract,
    )
    cfg = PrtTextConfig(pipeline="text_coord", tech_requirements_source="off", raster_dpi=120)
    doc = run_prt_text_extract(
        pdf,
        js,
        tmp_path / "out",
        cfg=cfg,
        service_cfg=SimpleNamespace(raster_dpi=150, raw={}),
    )
    assert called.get("cad")
    assert called.get("dpi") == 120
    assert called.get("force_paddle") == ["note"]
    assert doc["stats"]["pipeline"] == "text_coord_cad_ocr"
    assert doc["stats"]["title_block"] == 1
    assert doc["stats"]["tech_requirements_source"] == "text_coord_note_paddle"
    assert doc["artifacts"]["pipeline"] == "text_coord_cad_ocr"
    assert doc["artifacts"]["cad_ocr_force_paddle_regions"] == "note"
