# -*- coding: utf-8 -*-
"""子类型上下文解析与模型审核过滤冒烟。"""

from __future__ import annotations

from drawing_review_service.models.schemas import AnnotationRecord
from audit_engine_service.adapters.resolve_annotation_context import (
    classify_annotation_for_subtype_rule,
)


def _gdt_ann(aid: str, feature_zh: str) -> AnnotationRecord:
    return AnnotationRecord(
        annotation_id=aid,
        source="YOLO",
        class_name="gdt",
        bbox=[0, 0, 1, 1],
        region="drawing",
        content=f"{feature_zh}|0.02",
        crop_path="",
        vlm_json={
            "type": "gdt",
            "feature": feature_zh,
            "tolerance": "0.02",
            "datum": "",
            "raw_text": f"{feature_zh}|0.02",
        },
        attribute_ids=["geometric_tolerance"],
        attributes_zh="形位公差",
    )


def test_skip_mismatched_gdt_subtype():
    rule_anno = {
        "id": "tolerance_feature_straightness",
        "label_zh": "直线度",
        "value": "straightness",
        "parentField": "tolerance_feature",
    }
    d = classify_annotation_for_subtype_rule(
        _gdt_ann("a1", "平面度"),
        dimension_type_id="geometric_tolerance",
        annotation_type=rule_anno,
    )
    assert d["action"] == "skip"
    assert "flatness" in d["reason"] or "不匹配" in d["reason"]


def test_audit_matching_gdt_subtype():
    rule_anno = {
        "id": "tolerance_feature_straightness",
        "label_zh": "直线度",
        "value": "straightness",
        "parentField": "tolerance_feature",
    }
    d = classify_annotation_for_subtype_rule(
        _gdt_ann("a2", "直线度"),
        dimension_type_id="geometric_tolerance",
        annotation_type=rule_anno,
    )
    assert d["action"] == "audit"
    assert d["context"]["value"] == "straightness"


def test_no_subtype_means_audit_all():
    d = classify_annotation_for_subtype_rule(
        _gdt_ann("a3", "平面度"),
        dimension_type_id="geometric_tolerance",
        annotation_type=None,
    )
    assert d["action"] == "audit_all"


def _tol_ann(aid: str, *, content: str, vlm_json: dict | None = None) -> AnnotationRecord:
    return AnnotationRecord(
        annotation_id=aid,
        source="YOLO" if vlm_json else "OCR",
        class_name="dimension",
        bbox=[0, 0, 1, 1],
        region="drawing",
        content=content,
        crop_path="",
        vlm_json=vlm_json,
        attribute_ids=["dimension_tolerance"],
        attributes_zh="尺寸公差",
    )


_SYM_RULE = {
    "id": "tolerance_kinds_symmetric_tolerance",
    "label_zh": "对称公差",
    "value": "symmetric_tolerance",
    "parentField": "tolerance_kinds",
}
_ASYM_RULE = {
    "id": "tolerance_kinds_asymmetric_tolerance",
    "label_zh": "非对称公差",
    "value": "asymmetric_tolerance",
    "parentField": "tolerance_kinds",
}
_FIT_RULE = {
    "id": "tolerance_kinds_fit_tolerance",
    "label_zh": "配合公差",
    "value": "fit_tolerance",
    "parentField": "tolerance_kinds",
}


def test_tol_skip_asymmetric_when_rule_is_symmetric():
    d = classify_annotation_for_subtype_rule(
        _tol_ann(
            "t1",
            content=r"\Phi 30.80^{+0.05}_{-0.08}",
            vlm_json={
                "type": "dimension",
                "raw_text": r"\Phi 30.80^{+0.05}_{-0.08}",
                "prefix": "Φ",
                "base_value": "30.80",
                "fit_code": "",
                "upper_val": "+0.05",
                "lower_val": "-0.08",
            },
        ),
        dimension_type_id="dimension_tolerance",
        annotation_type=_SYM_RULE,
    )
    assert d["action"] == "skip"
    assert "asymmetric_tolerance" in (d["context"].get("values") or [])


def test_tol_audit_symmetric_match():
    d = classify_annotation_for_subtype_rule(
        _tol_ann("t2", content="26±0.1"),
        dimension_type_id="dimension_tolerance",
        annotation_type=_SYM_RULE,
    )
    assert d["action"] == "audit"
    assert "symmetric_tolerance" in (d["context"].get("values") or [])


def test_tol_symmetric_plus_fit_matches_either_rule():
    # OCR 对称路径会提前 return，配合需 VLM fit_code；标签可并存
    ann = _tol_ann(
        "t3",
        content="50±0.05 H7",
        vlm_json={
            "type": "dimension",
            "raw_text": "50±0.05 H7",
            "prefix": "",
            "base_value": "50",
            "fit_code": "H7",
            "upper_val": "+0.05",
            "lower_val": "-0.05",
        },
    )
    d_sym = classify_annotation_for_subtype_rule(
        ann,
        dimension_type_id="dimension_tolerance",
        annotation_type=_SYM_RULE,
    )
    d_fit = classify_annotation_for_subtype_rule(
        ann,
        dimension_type_id="dimension_tolerance",
        annotation_type=_FIT_RULE,
    )
    d_asym = classify_annotation_for_subtype_rule(
        ann,
        dimension_type_id="dimension_tolerance",
        annotation_type=_ASYM_RULE,
    )
    assert d_sym["action"] == "audit"
    assert d_fit["action"] == "audit"
    assert d_asym["action"] == "skip"
    kinds = d_sym["context"].get("values") or []
    assert "symmetric_tolerance" in kinds
    assert "fit_tolerance" in kinds


def test_tol_no_subtype_means_audit_all():
    d = classify_annotation_for_subtype_rule(
        _tol_ann("t4", content="26±0.1"),
        dimension_type_id="dimension_tolerance",
        annotation_type=None,
    )
    assert d["action"] == "audit_all"
