import sys
from pathlib import Path

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from drawing_review_service.parse.annotation_source import resolve_annotation_display_source
from drawing_review_service.parse.summary import build_parse_summary
from drawing_review_service.models.schemas import AnnotationRecord, TextAreaData, UnifiedDrawingModel


def test_ocr_row_is_ocr():
    assert (
        resolve_annotation_display_source(
            row_src="OCR",
            attribute_ids=["linear_dimension"],
            class_name="",
        )
        == "OCR"
    )


def test_yolo_native_classes():
    assert (
        resolve_annotation_display_source(
            row_src="YOLO",
            attribute_ids=["geometric_tolerance"],
            class_name="gdt",
        )
        == "YOLO"
    )


def test_cad_source_preserved():
    assert (
        resolve_annotation_display_source(
            row_src="CAD",
            attribute_ids=["linear_dimension"],
            class_name="linear_dimension",
        )
        == "CAD"
    )


def test_yolo_fine_grained_attribute_stays_yolo():
    assert (
        resolve_annotation_display_source(
            row_src="YOLO",
            attribute_ids=["linear_dimension"],
            class_name="dimension",
        )
        == "YOLO"
    )


def test_section_view_on_yolo_stays_yolo():
    assert (
        resolve_annotation_display_source(
            row_src="YOLO",
            attribute_ids=["section_view_name"],
            class_name="剖视图名称",
        )
        == "YOLO"
    )


def test_ocr_crop_path_forces_ocr():
    assert (
        resolve_annotation_display_source(
            row_src="YOLO",
            attribute_ids=["linear_dimension"],
            class_name="",
            crop_path="/tmp/parse/annotations/ocr_crops/ann_00004.png",
        )
        == "OCR"
    )


def test_build_parse_summary_ocr_crop_path():
    drawing = UnifiedDrawingModel(
        drawing_id="d1",
        image_path="/tmp/x.png",
        text_areas=TextAreaData(),
        annotations=[
            AnnotationRecord(
                annotation_id="ann_00001",
                source="YOLO",
                class_name="",
                bbox=[1, 2, 3, 4],
                region="drawing#1",
                content="57.10",
                crop_path="/tmp/ocr_crops/ann_00001.png",
                attribute_ids=["linear_dimension"],
                attributes_zh="尺寸数字",
            )
        ],
    )
    summary = build_parse_summary(drawing)
    assert summary["annotations"]["items"][0]["source"] == "OCR"


def test_build_parse_summary_orientation():
    drawing = UnifiedDrawingModel(
        drawing_id="d1",
        image_path="/tmp/upright.png",
        text_areas=TextAreaData(),
        annotations=[],
        parse_artifacts={
            "orientation_enabled": "true",
            "source_image_path": "/tmp/source.png",
            "detected_rotation_deg": "90",
            "correction_rotation_deg": "90",
            "correction_applied": "true",
        },
    )
    summary = build_parse_summary(drawing)
    orient = summary["orientation"]
    assert orient["detected_rotation_deg"] == 90
    assert orient["detected_dir"] == "右"
    assert orient["correction_applied"] is True
