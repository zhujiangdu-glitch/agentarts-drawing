from pathlib import Path

from PIL import Image

from drawing_review_service.parse.orchestrator import build_annotations_from_rows


def test_build_annotations_from_api_rows(tmp_path: Path):
    img_path = tmp_path / "img.png"
    Image.new("RGB", (100, 100), (255, 255, 255)).save(img_path)
    export_rows = [
        {
            "source": "YOLO",
            "class_name": "gdt",
            "detection_box": "10.0,20.0,30.0,40.0",
            "xyxy": [10.0, 20.0, 30.0, 40.0],
            "region": "drawing#1",
            "content": "//|0.1|A",
            "vlm_json": '{"type":"gdt","frames":[]}',
            "summary": "ok",
            "confidence": 0.9,
            "index": 1,
            "dimension_attribute_ids": ["geometric_tolerance"],
            "dimension_attributes_zh": "形位公差",
        }
    ]
    recs = build_annotations_from_rows(
        export_rows,
        image_path=str(img_path),
        crop_out_dir=tmp_path / "out",
    )
    assert len(recs) == 1
    assert recs[0].annotation_id == "ann_00001"
    assert recs[0].class_name == "gdt"
    assert recs[0].crop_path
    assert Path(recs[0].crop_path).is_file()
    assert recs[0].attribute_ids == ["geometric_tolerance"]
