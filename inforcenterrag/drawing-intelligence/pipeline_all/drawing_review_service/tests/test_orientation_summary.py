"""方向摘要（API / 前端）回退读取 orientation.json。"""

import json
from pathlib import Path

from drawing_review_service.models.schemas import TextAreaData, UnifiedDrawingModel
from drawing_review_service.parse.page_orientation import build_orientation_summary
from drawing_review_service.parse.summary import build_parse_summary


def test_build_orientation_summary_from_json_fallback(tmp_path):
    orient_dir = tmp_path / "parse" / "orientation"
    orient_dir.mkdir(parents=True)
    upright = orient_dir / "page_upright.png"
    upright.write_bytes(b"png")
    orient_json = orient_dir / "orientation.json"
    orient_json.write_text(
        json.dumps(
            {
                "enabled": True,
                "detected_rotation_deg": 90,
                "correction_rotation_deg": 90,
                "correction_applied": True,
                "fallback": None,
                "service_response": {"detected_dir": "右"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    artifacts = {"image_path": str(upright)}
    summary = build_orientation_summary(artifacts)
    assert summary["detected_rotation_deg"] == 90
    assert summary["correction_applied"] is True
    assert summary["detected_dir"] == "右"


def test_build_parse_summary_fallback_for_legacy_job(tmp_path):
    orient_dir = tmp_path / "parse" / "orientation"
    orient_dir.mkdir(parents=True)
    upright = orient_dir / "page_upright.png"
    upright.write_bytes(b"png")
    orient_json = orient_dir / "orientation.json"
    orient_json.write_text(
        json.dumps(
            {
                "enabled": True,
                "detected_rotation_deg": 180,
                "correction_applied": True,
                "service_response": {"detected_dir": "下"},
            }
        ),
        encoding="utf-8",
    )
    drawing = UnifiedDrawingModel(
        drawing_id="d1",
        image_path=str(upright),
        text_areas=TextAreaData(),
        annotations=[],
        parse_artifacts={
            "image_path": str(upright),
            "source_image_path": str(tmp_path / "source.png"),
        },
    )
    out = build_parse_summary(drawing)
    assert out["orientation"]["detected_rotation_deg"] == 180
    assert out["orientation"]["correction_applied"] is True
