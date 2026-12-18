import pytest

from drawing_review_service.models.annotation_targets import (
    DETECTION_CLASS_TO_ATTRIBUTE,
    annotation_matches_target,
    annotation_target_label,
    list_all_annotation_targets,
    list_annotation_attributes,
    list_legacy_detection_aliases,
    resolve_target_attribute_ids,
    set_attribute_catalog_cache,
    valid_annotation_target_ids,
)
from drawing_review_service.models.schemas import AnnotationRecord, RuleDefinition, RuleType


@pytest.fixture(autouse=True)
def _mock_attribute_pool():
    set_attribute_catalog_cache(
        [
            {"id": "diameter", "label_zh": "直径标注", "label_en": "diameter"},
            {"id": "dimension_tolerance", "label_zh": "尺寸公差", "label_en": "dimension_tolerance"},
            {"id": "geometric_tolerance", "label_zh": "形位公差", "label_en": "geometric_tolerance"},
            {"id": "hole", "label_zh": "孔标注", "label_en": "hole"},
            {"id": "roughness", "label_zh": "表面粗糙度", "label_en": "roughness"},
            {"id": "linear_dimension", "label_zh": "尺寸数字", "label_en": "linear_dimension"},
            {"id": "radius", "label_zh": "半径标注", "label_en": "radius"},
        ]
    )


def test_attribute_pool_count():
    attrs = list_annotation_attributes()
    assert len(attrs) >= 5
    assert "unclassified" not in {a["id"] for a in attrs}


def test_annotation_targets_only_attributes():
    targets = list_all_annotation_targets()
    assert all(t["group"] == "attribute" for t in targets)
    assert "gdt" not in {t["id"] for t in targets}


def test_valid_targets_include_legacy_coarse_and_attributes():
    ids = valid_annotation_target_ids()
    assert "gdt" in ids
    assert "hole" in ids
    assert "roughness" in ids
    assert "symmetric_tolerance" in ids
    assert "surface_roughness" in ids
    assert "asymmetric_tolerance" in ids
    assert "hole_annotation" in ids


def test_legacy_attribute_alias_resolves():
    assert resolve_target_attribute_ids("symmetric_tolerance") == {"dimension_tolerance"}
    assert resolve_target_attribute_ids("surface_roughness") == {"roughness"}
    assert annotation_target_label("symmetric_tolerance") == annotation_target_label("dimension_tolerance")


def test_legacy_alias_mapping():
    aliases = {a["id"]: a["attribute_id"] for a in list_legacy_detection_aliases()}
    assert aliases["dimension"] == "dimension_tolerance"
    assert aliases["gdt"] == "geometric_tolerance"
    assert aliases["hole"] == "hole"
    assert aliases["roughness"] == "roughness"
    assert DETECTION_CLASS_TO_ATTRIBUTE == aliases


def test_coarse_target_label_resolves_to_fine():
    assert annotation_target_label("hole") == "孔标注"
    assert annotation_target_label("dimension") == annotation_target_label("dimension_tolerance")


def test_annotation_matches_attribute_target():
    ann = AnnotationRecord(
        annotation_id="ann_00001",
        source="YOLO",
        class_name="dimension",
        bbox=[0, 0, 10, 10],
        region="drawing#1",
        content="Φ30",
        crop_path="/tmp/c.png",
        attribute_ids=["diameter", "dimension_tolerance"],
        attributes_zh="直径标注;尺寸公差",
    )
    assert annotation_matches_target(ann, "diameter")
    assert annotation_matches_target(ann, "dimension_tolerance")
    assert annotation_matches_target(ann, "dimension")
    assert annotation_matches_target(ann, "fit_code") is False


def test_coarse_dimension_target_not_match_linear_only():
    ann = AnnotationRecord(
        annotation_id="ann_00003",
        source="OCR",
        class_name="",
        bbox=[0, 0, 10, 10],
        region="drawing#1",
        content="6",
        crop_path="/tmp/c.png",
        attribute_ids=["linear_dimension"],
        attributes_zh="尺寸数字",
    )
    assert annotation_matches_target(ann, "linear_dimension")
    assert annotation_matches_target(ann, "dimension") is False
    assert resolve_target_attribute_ids("dimension") == {"dimension_tolerance"}


def test_rule_accepts_attribute_target():
    rule = RuleDefinition(
        rule_id="r1",
        name="直径",
        rule_type=RuleType.KNOWN_ANNOTATION,
        target_area_or_class="diameter",
        audit_prompt="检查直径标注",
    )
    rule.validate()


def test_rule_accepts_legacy_coarse_target():
    rule = RuleDefinition(
        rule_id="r2",
        name="孔",
        rule_type=RuleType.KNOWN_ANNOTATION,
        target_area_or_class="hole",
        audit_prompt="检查孔标注",
    )
    rule.validate()


def test_legacy_yolo_fallback_for_attribute_rule():
    ann = AnnotationRecord(
        annotation_id="ann_00002",
        source="YOLO",
        class_name="gdt",
        bbox=[0, 0, 10, 10],
        region="drawing#1",
        content="",
        crop_path="/tmp/c.png",
    )
    assert annotation_matches_target(ann, "geometric_tolerance")
    assert annotation_matches_target(ann, "gdt")
