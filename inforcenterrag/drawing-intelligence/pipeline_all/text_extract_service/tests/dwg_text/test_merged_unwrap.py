"""DWG merged 包装层解包与 text_areas 转换。"""

from __future__ import annotations

from text_extract_service.pipeline.runner import _merged_to_text_areas, unwrap_merged_payload


def test_unwrap_merged_payload_nested() -> None:
    inner = {"title_block": [{"label": "图号", "value": "A-01"}], "bom": []}
    wrapped = {"merged": inner, "merged_path": "/tmp/x.json", "tables": []}
    assert unwrap_merged_payload(wrapped) == inner


def test_unwrap_merged_payload_flat() -> None:
    flat = {"title_block": [{"label": "x", "value": "y"}]}
    assert unwrap_merged_payload(flat) == flat


def test_merged_to_text_areas_from_wrapped_file_shape() -> None:
    wrapped = {
        "merged": {
            "title_block": [{"label": "重量", "value": "3.3"}],
            "bom": [],
            "revisions": [{"版本": "A"}],
            "technical_requirements": [{"text": "淬火 HRC58-62"}],
        },
        "tables": [],
    }
    ta = _merged_to_text_areas(wrapped)
    assert len(ta.title_block) == 1
    assert len(ta.revisions) == 1
    assert ta.technical_requirements and len(ta.technical_requirements) == 1
