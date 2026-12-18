"""文本解析结果校验。"""

from __future__ import annotations

import json
from pathlib import Path

from drawing_review_service.models.schemas import TextAreaData
from drawing_review_service.parse.text_parse_status import (
    assess_text_parse_outcome,
    load_merged_sources_errors,
    text_parse_pipeline_finished,
)


def test_assess_failed_when_merged_has_429_only(tmp_path: Path) -> None:
    merged = {
        "sources": [
            {"crop_id": "title", "error": "429 Too Many Requests"},
            {"crop_id": "bom", "error": "429 Too Many Requests"},
        ]
    }
    merged_path = tmp_path / "merged.json"
    merged_path.write_text(json.dumps(merged), encoding="utf-8")
    art = {"text_merged_json": str(merged_path)}
    st, err = assess_text_parse_outcome(TextAreaData(), art)
    assert st == "failed"
    assert "429" in err


def test_assess_done_when_has_content(tmp_path: Path) -> None:
    merged = {"sources": [{"crop_id": "title", "error": "429 Too Many Requests"}]}
    merged_path = tmp_path / "merged.json"
    merged_path.write_text(json.dumps(merged), encoding="utf-8")
    ta = TextAreaData(title_block=[{"field": "图号", "value": "A-01"}])
    st, err = assess_text_parse_outcome(ta, {"text_merged_json": str(merged_path)})
    assert st == "done"
    assert "部分区域" in err


def test_text_parse_pipeline_finished(tmp_path: Path) -> None:
    merged_path = tmp_path / "merged.json"
    merged_path.write_text("{}", encoding="utf-8")
    assert not text_parse_pipeline_finished({})
    assert not text_parse_pipeline_finished({"text_merged_json": str(tmp_path / "missing.json")})
    assert text_parse_pipeline_finished({"text_merged_json": str(merged_path)})
    meta_path = tmp_path / "coord_meta.json"
    meta_path.write_text("{}", encoding="utf-8")
    assert text_parse_pipeline_finished({"text_coord_meta": str(meta_path)})
    # CAD 导出的 text.json（PRT/DWG 标注轨也会写）不是四块完成标志
    cad_path = tmp_path / "text.json"
    cad_path.write_text("{}", encoding="utf-8")
    assert not text_parse_pipeline_finished({"cad_text_json": str(cad_path)})


def test_load_merged_sources_errors(tmp_path: Path) -> None:
    merged_path = tmp_path / "merged.json"
    merged_path.write_text(
        json.dumps({"sources": [{"crop_id": "x", "error": "timeout"}]}),
        encoding="utf-8",
    )
    errs = load_merged_sources_errors({"text_merged_json": str(merged_path)})
    assert len(errs) == 1
    assert "timeout" in errs[0]
