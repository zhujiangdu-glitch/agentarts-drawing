"""orchestrator：DWG export_row（source=CAD）转 AnnotationRecord。"""

from pathlib import Path

from drawing_review_service.parse.orchestrator import build_annotations_from_rows


def test_build_annotations_accepts_cad_source(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "drawing_review_service.parse.orchestrator.save_bbox_crop",
        lambda image_path, bbox, out: str(out),
    )
    rows = [
        {
            "index": 1,
            "source": "CAD",
            "class_name": "dimension",
            "cad_type": "dimension",
            "content": "50",
            "xyxy": [10.0, 20.0, 30.0, 40.0],
            "vlm_json": '{"type":"dimension","value":"50"}',
            "dimension_attribute_ids": ["dimension_tolerance"],
            "confidence": 0.9,
        }
    ]
    out = tmp_path / "ann"
    recs = build_annotations_from_rows(rows, image_path="/tmp/page.png", crop_out_dir=out)
    assert len(recs) == 1
    assert recs[0].content == "50"
    assert recs[0].source == "CAD"
    assert "dimension_tolerance" in recs[0].attribute_ids


def test_build_annotations_skips_cad_without_attrs(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "drawing_review_service.parse.orchestrator.save_bbox_crop",
        lambda image_path, bbox, out: str(out),
    )
    rows = [
        {
            "index": 1,
            "source": "CAD",
            "content": "noise",
            "xyxy": [1, 2, 3, 4],
            "dimension_attribute_ids": [],
        }
    ]
    recs = build_annotations_from_rows(rows, image_path="/tmp/page.png", crop_out_dir=tmp_path)
    assert recs == []
