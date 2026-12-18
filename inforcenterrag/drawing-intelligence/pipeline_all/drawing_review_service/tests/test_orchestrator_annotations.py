import json
from pathlib import Path

from PIL import Image

from drawing_review_service.parse.orchestrator import build_annotations_from_rows


def test_build_annotations_includes_ocr_with_attributes(tmp_path):
    export_rows = [
        {
            "source": "YOLO",
            "class_name": "dimension",
            "content": '{"type":"dimension","prefix":"Φ","upper_val":"+0.1","lower_val":"-0.1"}',
            "vlm_json": '{"type":"dimension","prefix":"Φ","upper_val":"+0.1","lower_val":"-0.1"}',
            "detection_box": "10,10,50,50",
            "xyxy": [10, 10, 50, 50],
            "region": "drawing#1",
            "confidence": 0.9,
            "index": 1,
            "dimension_attribute_ids": ["asymmetric_tolerance"],
            "dimension_attributes_zh": "非对称公差",
        },
        {
            "source": "OCR",
            "content": "R4.5",
            "detection_box": "100,100,150,130",
            "xyxy": [100, 100, 150, 130],
            "region": "drawing#1",
            "confidence": 0.99,
            "index": 2,
            "dimension_attribute_ids": ["radius"],
            "dimension_attributes_zh": "半径标注",
        },
        {
            "source": "OCR",
            "content": "plain text",
            "detection_box": "200,200,250,230",
            "xyxy": [200, 200, 250, 230],
            "region": "drawing#1",
            "confidence": 0.5,
            "index": 3,
            "dimension_attribute_ids": [],
        },
    ]

    img_path = tmp_path / "img.png"
    Image.new("RGB", (300, 300), (255, 255, 255)).save(img_path)

    anns = build_annotations_from_rows(
        export_rows,
        image_path=str(img_path),
        crop_out_dir=tmp_path / "out",
    )

    assert len(anns) == 2
    yolo = next(a for a in anns if a.class_name == "dimension")
    ocr = next(a for a in anns if a.content == "R4.5")
    assert yolo.source == "YOLO"
    assert ocr.source == "OCR"
    assert yolo.class_name == "dimension"
    assert ocr.content == "R4.5"
    assert "radius" in ocr.attribute_ids
    assert ocr.crop_path
    assert not any(a.content == "plain text" for a in anns)


def test_linear_dimension_on_yolo_keeps_yolo_source(tmp_path):
    export_rows = [
        {
            "source": "YOLO",
            "class_name": "dimension",
            "content": "6",
            "detection_box": "10,10,50,50",
            "xyxy": [10, 10, 50, 50],
            "region": "drawing#1",
            "confidence": 0.9,
            "index": 1,
            "dimension_attribute_ids": ["linear_dimension"],
            "dimension_attributes_zh": "尺寸数字",
        }
    ]

    img_path = tmp_path / "img.png"
    Image.new("RGB", (100, 100), (255, 255, 255)).save(img_path)

    anns = build_annotations_from_rows(
        export_rows,
        image_path=str(img_path),
        crop_out_dir=tmp_path / "out",
    )

    assert len(anns) == 1
    assert anns[0].source == "YOLO"
    assert "linear_dimension" in anns[0].attribute_ids


def test_skips_artifact_tagged_rows(tmp_path):
    export_rows = [
        {
            "source": "OCR",
            "content": "noise",
            "detection_box": "1,1,10,10",
            "artifact_tag": "过滤",
            "index": 1,
            "dimension_attribute_ids": ["radius"],
        }
    ]
    img_path = tmp_path / "img.png"
    Image.new("RGB", (50, 50), (255, 255, 255)).save(img_path)
    anns = build_annotations_from_rows(export_rows, image_path=str(img_path), crop_out_dir=tmp_path / "out")
    assert anns == []
