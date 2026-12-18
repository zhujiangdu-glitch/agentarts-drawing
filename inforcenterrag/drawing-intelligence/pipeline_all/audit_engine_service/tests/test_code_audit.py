# -*- coding: utf-8 -*-
"""可解释代码审核冒烟：文本区区域存在性 + 绘图区展开。"""

from __future__ import annotations

from audit_engine_service.report_map import build_review_report
from audit_engine_service.rule_expand import expand_rules_for_drawing_audit, expand_rules_for_text_audit
from audit_engine_service.runner import run_code_audit


def test_expand_text_area_existence():
    rule = {
        "id": "r1",
        "rule_id": "r1",
        "name": "标题栏存在",
        "rule_category": "structured",
        "review_area": "title_block",
        "severity": "ERROR",
        "conditions": [
            {
                "condition_kind": "area_existence",
                "existence_target": "first_page_table",
                "natural_language": "首页必须有标题栏",
            }
        ],
    }
    flat = expand_rules_for_text_audit([rule])
    assert len(flat) == 1
    assert flat[0]["condition_kind"] == "area_existence"
    assert flat[0]["id"] == "r1"


def test_expand_drawing_requires_dimension_and_audit_item():
    rule = {
        "id": "d1",
        "rule_category": "structured",
        "review_area": "drawing_area",
        "conditions": [
            {
                "dimensionType": "diameter",
                "auditItem": {"id": "diameter_value", "type": "float"},
                "operator": {"id": "gt"},
                "value": 0,
            }
        ],
    }
    flat = expand_rules_for_drawing_audit([rule])
    assert len(flat) == 1
    assert flat[0]["dimensionType"] == "diameter"


def test_run_code_audit_text_pass():
    rule = {
        "rule_id": "r_title",
        "name": "标题栏存在",
        "rule_category": "structured",
        "review_area": "title_block",
        "severity": "ERROR",
        "conditions": [
            {
                "condition_kind": "area_existence",
                "existence_target": "first_page_table",
            }
        ],
    }
    drawing = {
        "drawing_id": "demo",
        "image_path": "",
        "text_areas": {
            "title_block": [{"label": "图号", "value": "A-001"}],
            "bom": [],
            "revisions": [],
        },
        "annotations": [],
    }
    report = run_code_audit(unified_drawing=drawing, rules=[rule], page_1based=1)
    assert report["overall_status"] == "PASS"
    assert report["summary"]["total_rules"] == 1
    assert report["results"][0]["audit_status"] == "PASS"
    assert report["results"][0]["rule_type"] == "TEXT_AREA"


def test_run_code_audit_text_fail():
    rule = {
        "rule_id": "r_title2",
        "name": "标题栏存在",
        "rule_category": "structured",
        "review_area": "title_block",
        "severity": "ERROR",
        "modification_suggestion": "请补充标题栏",
        "conditions": [
            {
                "condition_kind": "area_existence",
                "existence_target": "first_page_table",
            }
        ],
    }
    drawing = {
        "drawing_id": "demo",
        "image_path": "",
        "text_areas": {"title_block": [], "bom": [], "revisions": []},
        "annotations": [],
    }
    report = run_code_audit(unified_drawing=drawing, rules=[rule], page_1based=1)
    assert report["overall_status"] == "FAIL"
    assert report["results"][0]["audit_status"] == "FAIL"
    assert report["results"][0]["modification_suggestion"] == "请补充标题栏"


def test_build_review_report_empty():
    r = build_review_report([])
    assert r["overall_status"] == "PASS"
    assert r["summary"]["total_rules"] == 0


def test_field_required_skipped_when_area_missing():
    """区域不存在时，字段存在性应跳过而非失败。"""
    from audit_engine_service.audit.text_runner import run_text_audit

    rule = {
        "id": "f1",
        "rule_id": "f1",
        "review_area": "title_block",
        "condition_kind": "field_required",
        "existence_target": "field_required",
        "property": "图号",
        "target_label": "图号",
    }
    drawing_areas = {"title_block": [], "bom": [], "revisions": []}
    results = run_text_audit(drawing_areas, [rule], page_1based=1)
    assert len(results) == 1
    assert results[0]["skipped"] is True
    assert "不存在" in results[0]["message"]


def test_field_required_fails_when_area_exists_but_field_missing():
    from audit_engine_service.audit.text_runner import run_text_audit

    rule = {
        "id": "f2",
        "rule_id": "f2",
        "review_area": "title_block",
        "condition_kind": "field_required",
        "existence_target": "field_required",
        "property": "图号",
        "target_label": "图号",
    }
    drawing_areas = {
        "title_block": [{"label": "名称", "value": "零件A"}],
        "bom": [],
        "revisions": [],
    }
    results = run_text_audit(drawing_areas, [rule], page_1based=1)
    assert len(results) == 1
    assert results[0]["skipped"] is False
    assert results[0]["passed"] is False
    assert "字段不存在" in results[0]["message"]


def test_title_block_content_all_properties_expands():
    from audit_engine_service.audit.property_expand import ALL_PROPERTIES
    from audit_engine_service.audit.text_runner import run_text_audit

    rule = {
        "id": "all-c",
        "rule_id": "all-c",
        "review_area": "title_block",
        "condition_kind": "content",
        "property": ALL_PROPERTIES,
        "operator": {"id": "contains"},
        "value": "A",
    }
    drawing_areas = {
        "title_block": [
            {"label": "图号", "value": "A-001"},
            {"label": "名称", "value": "零件B"},
        ],
        "bom": [],
        "revisions": [],
    }
    results = run_text_audit(drawing_areas, [rule], page_1based=1)
    assert len(results) == 2
    item_ids = {r["audit_item_id"] for r in results}
    assert item_ids == {"图号", "名称"}
    by_id = {r["audit_item_id"]: r for r in results}
    assert by_id["图号"]["passed"] is True
    assert by_id["名称"]["passed"] is False


def test_bom_field_required_all_properties_expands():
    from audit_engine_service.audit.property_expand import ALL_PROPERTIES
    from audit_engine_service.audit.text_runner import run_text_audit

    rule = {
        "id": "all-f",
        "rule_id": "all-f",
        "review_area": "bom",
        "condition_kind": "field_required",
        "existence_target": "field_required",
        "property": ALL_PROPERTIES,
    }
    field_library = {"fields": {"bom": ["序号", "备注"]}}
    drawing_areas = {
        "title_block": [],
        "bom": [
            {"序号": "1", "备注": "调质"},
            {"序号": "2", "名称": "轴"},
        ],
        "revisions": [],
    }
    results = run_text_audit(
        drawing_areas,
        [rule],
        page_1based=1,
        field_library=field_library,
    )
    assert len(results) == 4
    passed_n = sum(1 for r in results if r["passed"])
    failed_n = sum(1 for r in results if not r["passed"] and not r["skipped"])
    assert passed_n == 3
    assert failed_n == 1
    assert any("列不存在" in r["message"] for r in results)


def test_field_required_all_without_library_fails():
    from audit_engine_service.audit.property_expand import ALL_PROPERTIES
    from audit_engine_service.audit.text_runner import run_text_audit

    rule = {
        "id": "all-f2",
        "rule_id": "all-f2",
        "review_area": "title_block",
        "condition_kind": "field_required",
        "existence_target": "field_required",
        "property": ALL_PROPERTIES,
    }
    drawing_areas = {
        "title_block": [{"label": "图号", "value": "A-001"}],
        "bom": [],
        "revisions": [],
    }
    results = run_text_audit(drawing_areas, [rule], page_1based=1, field_library=None)
    assert len(results) == 1
    assert results[0]["passed"] is False
    assert "字段库" in results[0]["message"]


def test_format_segment_all_properties_expands():
    from audit_engine_service.audit.property_expand import ALL_PROPERTIES
    from audit_engine_service.audit.text_runner import run_text_audit

    rule = {
        "id": "all-fmt-seg",
        "rule_id": "all-fmt-seg",
        "review_area": "title_block",
        "condition_kind": "format",
        "format_mode": "segment",
        "property": ALL_PROPERTIES,
        "attribute": "segment_left_to_right",
        "segments": [
            {"length": 1, "char_type": "digit"},
            {"length": 1, "char_type": "digit"},
        ],
        "part_count": 2,
        "separator": "",
    }
    drawing_areas = {
        "title_block": [
            {"label": "图号", "value": "12"},
            {"label": "版本", "value": "AB"},
        ],
        "bom": [],
        "revisions": [],
    }
    results = run_text_audit(drawing_areas, [rule], page_1based=1)
    assert len(results) == 2
    by_id = {r["audit_item_id"]: r for r in results}
    assert by_id["图号"]["passed"] is True
    assert by_id["版本"]["passed"] is False


def test_format_segment_all_properties_table_per_row():
    from audit_engine_service.audit.property_expand import ALL_PROPERTIES
    from audit_engine_service.audit.text_runner import run_text_audit

    rule = {
        "id": "all-fmt-bom",
        "rule_id": "all-fmt-bom",
        "review_area": "bom",
        "condition_kind": "format",
        "format_mode": "segment",
        "property": ALL_PROPERTIES,
        "attribute": "segment_left_to_right",
        "segments": [
            {"length": 1, "char_type": "digit"},
            {"length": 1, "char_type": "digit"},
        ],
        "part_count": 2,
        "separator": "",
    }
    drawing_areas = {
        "title_block": [],
        "bom": [
            {"序号": "12", "备注": "AB"},
            {"序号": "3", "备注": "45"},
        ],
        "revisions": [],
    }
    results = run_text_audit(drawing_areas, [rule], page_1based=1)
    assert len(results) == 4
    passed_n = sum(1 for r in results if r["passed"])
    assert passed_n == 2
    assert all(r.get("row_index") is not None for r in results)


def test_all_properties_skipped_when_area_missing():
    from audit_engine_service.audit.property_expand import ALL_PROPERTIES
    from audit_engine_service.audit.text_runner import run_text_audit

    rule = {
        "id": "all-skip",
        "rule_id": "all-skip",
        "review_area": "bom",
        "condition_kind": "content",
        "property": ALL_PROPERTIES,
        "operator": {"id": "contains"},
        "value": "x",
    }
    drawing_areas = {"title_block": [{"label": "图号", "value": "A"}], "revisions": []}
    results = run_text_audit(drawing_areas, [rule], page_1based=1)
    assert len(results) == 1
    assert results[0]["skipped"] is True
    assert "不存在" in results[0]["message"]


def test_bom_field_required_one_result_per_row():
    from audit_engine_service.audit.text_runner import run_text_audit

    rule = {
        "id": "b1",
        "rule_id": "b1",
        "review_area": "bom",
        "condition_kind": "field_required",
        "existence_target": "field_required",
        "property": "备注",
        "target_label": "备注",
    }
    drawing_areas = {
        "title_block": [],
        "bom": [
            {"序号": "1", "名称": "轴", "备注": "调质"},
            {"序号": "2", "名称": "套"},
            {"序号": "3", "名称": "垫片", "备注": ""},
        ],
        "revisions": [],
    }
    results = run_text_audit(drawing_areas, [rule], page_1based=1)
    assert len(results) == 3
    assert results[0]["passed"] is True
    assert results[0]["row_index"] == 0
    assert results[1]["passed"] is False
    assert results[1]["row_index"] == 1
    assert "列不存在" in results[1]["message"]
    assert results[2]["passed"] is False
    assert results[2]["row_index"] == 2
    assert "为空" in results[2]["message"]


def test_bom_content_one_result_per_row():
    from audit_engine_service.audit.text_runner import run_text_audit

    rule = {
        "id": "b2",
        "rule_id": "b2",
        "review_area": "bom",
        "condition_kind": "content",
        "property": "备注",
        "property_label": "备注",
        "operator": {"id": "contains"},
        "value": "调质",
    }
    drawing_areas = {
        "title_block": [],
        "bom": [
            {"序号": "1", "备注": "调质"},
            {"序号": "2", "备注": "镀锌"},
        ],
        "revisions": [],
    }
    results = run_text_audit(drawing_areas, [rule], page_1based=1)
    assert len(results) == 2
    assert results[0]["passed"] is True
    assert results[1]["passed"] is False


def test_bom_missing_column_fails_every_row():
    from audit_engine_service.audit.text_runner import run_text_audit

    rule = {
        "id": "b3",
        "rule_id": "b3",
        "review_area": "bom",
        "condition_kind": "content",
        "property": "备注",
        "property_label": "备注",
        "operator": {"id": "not_empty"},
    }
    drawing_areas = {
        "title_block": [],
        "bom": [
            {"序号": "1", "名称": "轴"},
            {"序号": "2", "名称": "套"},
        ],
        "revisions": [],
    }
    results = run_text_audit(drawing_areas, [rule], page_1based=1)
    assert len(results) == 2
    assert all(not r["passed"] and not r["skipped"] for r in results)
    assert all("列不存在" in r["message"] for r in results)


def test_area_existence_fails_when_area_key_missing():
    """缺少区域键时，区域存在性仍应判定失败（不应被跳过）。"""
    from audit_engine_service.audit.text_runner import run_text_audit

    rule = {
        "id": "a1",
        "rule_id": "a1",
        "review_area": "title_block",
        "condition_kind": "area_existence",
        "existence_target": "first_page_table",
        "target_label": "标题栏",
    }
    drawing_areas = {"bom": [], "revisions": []}
    results = run_text_audit(drawing_areas, [rule], page_1based=1)
    assert len(results) == 1
    assert results[0]["skipped"] is False
    assert results[0]["passed"] is False


def test_mixed_area_and_field_rules_when_area_missing():
    rule = {
        "rule_id": "mixed",
        "name": "标题栏规则",
        "rule_category": "structured",
        "review_area": "title_block",
        "severity": "ERROR",
        "conditions": [
            {
                "condition_kind": "area_existence",
                "existence_target": "first_page_table",
            },
            {
                "condition_kind": "field_required",
                "existence_target": "field_required",
                "property": "图号",
            },
        ],
    }
    drawing = {
        "drawing_id": "demo",
        "image_path": "",
        "text_areas": {"title_block": [], "bom": [], "revisions": []},
        "annotations": [],
    }
    report = run_code_audit(unified_drawing=drawing, rules=[rule], page_1based=1)
    assert report["overall_status"] == "FAIL"
    assert report["results"][0]["audit_status"] == "FAIL"


def test_content_fails_when_area_exists_but_field_missing():
    from audit_engine_service.audit.text_runner import run_text_audit

    rule = {
        "id": "c1",
        "rule_id": "c1",
        "review_area": "title_block",
        "condition_kind": "content",
        "property": "图号",
        "property_label": "图号",
        "operator": {"id": "eq"},
        "value": "A-001",
    }
    drawing_areas = {
        "title_block": [{"label": "名称", "value": "零件A"}],
        "bom": [],
        "revisions": [],
    }
    results = run_text_audit(drawing_areas, [rule], page_1based=1)
    assert len(results) == 1
    assert results[0]["skipped"] is False
    assert results[0]["passed"] is False
    assert "字段不存在" in results[0]["message"]


def test_content_skipped_when_area_missing():
    from audit_engine_service.audit.text_runner import run_text_audit

    rule = {
        "id": "c2",
        "rule_id": "c2",
        "review_area": "title_block",
        "condition_kind": "content",
        "property": "图号",
        "property_label": "图号",
        "operator": {"id": "eq"},
        "value": "A-001",
    }
    drawing_areas = {"title_block": [], "bom": [], "revisions": []}
    results = run_text_audit(drawing_areas, [rule], page_1based=1)
    assert len(results) == 1
    assert results[0]["skipped"] is True


def test_format_fails_when_area_exists_but_field_missing():
    from audit_engine_service.audit.text_runner import run_text_audit

    rule = {
        "id": "fmt1",
        "rule_id": "fmt1",
        "review_area": "title_block",
        "condition_kind": "format",
        "property": "图号",
        "property_label": "图号",
        "attribute": "char_type",
        "operator": {"id": "contains"},
        "value": "digit",
    }
    drawing_areas = {
        "title_block": [{"label": "名称", "value": "零件A"}],
        "bom": [],
        "revisions": [],
    }
    results = run_text_audit(drawing_areas, [rule], page_1based=1)
    assert len(results) == 1
    assert results[0]["skipped"] is False
    assert results[0]["passed"] is False
    assert "字段不存在" in results[0]["message"]


def test_expand_drawing_fit_tolerance_without_audit_item():
    rule = {
        "id": "fit1",
        "rule_category": "structured",
        "review_area": "drawing_area",
        "conditions": [
            {
                "dimensionType": "dimension_tolerance",
                "condition_kind": "fit_tolerance",
                "annotationType": {"value": "fit_tolerance"},
                "fit_constraints": {
                    "basis_system": "hole_basis",
                    "fit_property": "clearance",
                    "require_preferred": True,
                },
            }
        ],
    }
    flat = expand_rules_for_drawing_audit([rule])
    assert len(flat) == 1
    assert flat[0]["condition_kind"] == "fit_tolerance"
    assert flat[0]["fit_constraints"]["basis_system"] == "hole_basis"


def test_fit_tolerance_lookup_pass_preferred():
    from audit_engine_service.audit.fit_tolerance_check import check_fit_tolerance
    from audit_engine_service.audit.fit_tolerance_index import load_fit_tolerance_index

    index = load_fit_tolerance_index(reload=True)
    rule = {
        "id": "fit-r1",
        "dimensionType": "dimension_tolerance",
        "condition_kind": "fit_tolerance",
        "annotationType": {"value": "fit_tolerance"},
        "fit_constraints": {
            "basis_system": "hole_basis",
            "fit_property": "clearance",
            "require_preferred": True,
        },
    }
    params = {
        "tolerance_kinds": ["fit_tolerance"],
        "hole_fit_code": "H7",
        "shaft_fit_code": "g6",
    }
    results = check_fit_tolerance(rule, params, index=index)
    assert len(results) == 1
    assert results[0].passed
    assert "基孔制" in results[0].message
    assert "间隙配合" in results[0].message


def test_fit_tolerance_lookup_fail_wrong_property():
    from audit_engine_service.audit.fit_tolerance_check import check_fit_tolerance
    from audit_engine_service.audit.fit_tolerance_index import load_fit_tolerance_index

    index = load_fit_tolerance_index(reload=True)
    rule = {
        "id": "fit-r2",
        "dimensionType": "dimension_tolerance",
        "condition_kind": "fit_tolerance",
        "annotationType": {"value": "fit_tolerance"},
        "fit_constraints": {"fit_property": "interference"},
    }
    params = {
        "tolerance_kinds": ["fit_tolerance"],
        "hole_fit_code": "H7",
        "shaft_fit_code": "g6",
    }
    results = check_fit_tolerance(rule, params, index=index)
    assert len(results) == 1
    assert not results[0].passed
    assert "过盈" in results[0].message or "间隙" in results[0].message


def test_fit_tolerance_skipped_single_code():
    from audit_engine_service.audit.fit_tolerance_check import check_fit_tolerance

    rule = {
        "id": "fit-r3",
        "dimensionType": "dimension_tolerance",
        "condition_kind": "fit_tolerance",
        "annotationType": {"value": "fit_tolerance"},
        "fit_constraints": {"require_preferred": True},
    }
    params = {
        "tolerance_kinds": ["fit_tolerance"],
        "hole_fit_code": "H7",
        "shaft_fit_code": "",
    }
    results = check_fit_tolerance(rule, params)
    assert len(results) == 1
    assert results[0].skipped


def test_fit_tolerance_partial_fail_shows_passed_constraints():
    from audit_engine_service.audit.fit_tolerance_check import check_fit_tolerance
    from audit_engine_service.audit.fit_tolerance_index import load_fit_tolerance_index

    index = load_fit_tolerance_index(reload=True)
    rule = {
        "id": "fit-r5",
        "dimensionType": "dimension_tolerance",
        "condition_kind": "fit_tolerance",
        "annotationType": {"value": "fit_tolerance"},
        "fit_constraints": {
            "basis_system": "hole_basis",
            "fit_property": "transition",
        },
    }
    params = {
        "tolerance_kinds": ["fit_tolerance"],
        "hole_fit_code": "H8",
        "shaft_fit_code": "h7",
    }
    results = check_fit_tolerance(rule, params, index=index)
    assert len(results) == 1
    assert not results[0].passed
    msg = results[0].message
    assert "满足基孔制" in msg
    assert "要求过渡配合，实际为间隙配合" in msg


def test_fit_tolerance_fail_when_pair_not_in_table():
    from audit_engine_service.audit.fit_tolerance_check import check_fit_tolerance
    from audit_engine_service.audit.fit_tolerance_index import load_fit_tolerance_index

    index = load_fit_tolerance_index(reload=True)
    rule = {
        "id": "fit-r4",
        "dimensionType": "dimension_tolerance",
        "condition_kind": "fit_tolerance",
        "annotationType": {"value": "fit_tolerance"},
        "fit_constraints": {
            "basis_system": "hole_basis",
            "fit_property": "clearance",
            "require_preferred": True,
        },
    }
    params = {
        "tolerance_kinds": ["fit_tolerance"],
        "hole_fit_code": "H8",
        "shaft_fit_code": "k6",
    }
    results = check_fit_tolerance(rule, params, index=index)
    assert len(results) == 1
    assert not results[0].passed
    msg = results[0].message
    assert "不符合公差配合要求" in msg
    assert "不满足基孔制要求" in msg
    assert "不满足间隙配合要求" in msg
    assert "不满足国标优选配合要求" in msg
    assert "不在国标配合表" not in msg


def test_run_fit_tolerance_audit_integration():
    from audit_engine_service.audit.fit_tolerance_runner import run_fit_tolerance_audit

    parsed = [
        {
            "normalized_attribute_id": "dimension_tolerance",
            "attribute_id": "dimension_tolerance",
            "parse_ok": True,
            "annotation_id": "ann-1",
            "params": {
                "tolerance_kinds": ["fit_tolerance"],
                "hole_fit_code": "H7",
                "shaft_fit_code": "g6",
            },
        }
    ]
    rules = [
        {
            "id": "fit-rule",
            "dimensionType": "dimension_tolerance",
            "condition_kind": "fit_tolerance",
            "annotationType": {"value": "fit_tolerance"},
            "fit_constraints": {
                "basis_system": "hole_basis",
                "require_preferred": True,
            },
        }
    ]
    out = run_fit_tolerance_audit(parsed, rules)
    assert len(out) == 1
    assert out[0]["annotation_id"] == "ann-1"
    assert out[0].get("passed") is True
    assert not out[0].get("skipped")


def test_expand_drawing_symmetric_tolerance_without_audit_item():
    rule = {
        "id": "sym1",
        "rule_category": "structured",
        "review_area": "drawing_area",
        "conditions": [
            {
                "dimensionType": "dimension_tolerance",
                "condition_kind": "symmetric_tolerance",
                "annotationType": {"value": "symmetric_tolerance"},
                "symmetric_constraints": {
                    "limit_mode": "relative_base",
                    "operator": "lte",
                    "ratio": 0.01,
                },
            }
        ],
    }
    flat = expand_rules_for_drawing_audit([rule])
    assert len(flat) == 1
    assert flat[0]["condition_kind"] == "symmetric_tolerance"
    assert flat[0]["symmetric_constraints"]["ratio"] == 0.01


def test_symmetric_tolerance_relative_pass():
    from audit_engine_service.audit.symmetric_tolerance_check import check_symmetric_tolerance

    rule = {
        "id": "sym-r1",
        "dimensionType": "dimension_tolerance",
        "condition_kind": "symmetric_tolerance",
        "annotationType": {"value": "symmetric_tolerance"},
        "symmetric_constraints": {
            "limit_mode": "relative_base",
            "operator": "lte",
            "ratio": 0.01,
        },
    }
    params = {
        "tolerance_kinds": ["symmetric_tolerance"],
        "base_value": 50,
        "upper_deviation_value": 0.05,
        "lower_deviation_value": -0.05,
    }
    results = check_symmetric_tolerance(rule, params)
    assert len(results) == 1
    assert results[0].passed
    assert "满足" in results[0].message


def test_symmetric_tolerance_relative_fail():
    from audit_engine_service.audit.symmetric_tolerance_check import check_symmetric_tolerance

    rule = {
        "id": "sym-r2",
        "dimensionType": "dimension_tolerance",
        "condition_kind": "symmetric_tolerance",
        "annotationType": {"value": "symmetric_tolerance"},
        "symmetric_constraints": {
            "limit_mode": "relative_base",
            "operator": "lte",
            "ratio": 0.01,
        },
    }
    params = {
        "tolerance_kinds": ["symmetric_tolerance"],
        "base_value": 50,
        "upper_deviation_value": 1.0,
        "lower_deviation_value": -1.0,
    }
    results = check_symmetric_tolerance(rule, params)
    assert len(results) == 1
    assert not results[0].passed
    assert "不满足" in results[0].message


def test_symmetric_tolerance_absolute_pass():
    from audit_engine_service.audit.symmetric_tolerance_check import check_symmetric_tolerance

    rule = {
        "id": "sym-r3",
        "dimensionType": "dimension_tolerance",
        "condition_kind": "symmetric_tolerance",
        "annotationType": {"value": "symmetric_tolerance"},
        "symmetric_constraints": {
            "limit_mode": "absolute",
            "operator": "lte",
            "absolute_value": 0.05,
        },
    }
    params = {
        "tolerance_kinds": ["symmetric_tolerance"],
        "base_value": 50,
        "upper_deviation_value": 0.05,
        "lower_deviation_value": -0.05,
    }
    results = check_symmetric_tolerance(rule, params)
    assert len(results) == 1
    assert results[0].passed


def test_symmetric_tolerance_skip_no_half_width():
    from audit_engine_service.audit.symmetric_tolerance_check import check_symmetric_tolerance

    rule = {
        "id": "sym-r4",
        "dimensionType": "dimension_tolerance",
        "condition_kind": "symmetric_tolerance",
        "annotationType": {"value": "symmetric_tolerance"},
        "symmetric_constraints": {
            "limit_mode": "absolute",
            "operator": "lte",
            "absolute_value": 0.05,
        },
    }
    params = {"tolerance_kinds": ["symmetric_tolerance"]}
    results = check_symmetric_tolerance(rule, params)
    assert len(results) == 1
    assert results[0].skipped


def test_symmetric_tolerance_skip_no_base_for_relative():
    from audit_engine_service.audit.symmetric_tolerance_check import check_symmetric_tolerance

    rule = {
        "id": "sym-r5",
        "dimensionType": "dimension_tolerance",
        "condition_kind": "symmetric_tolerance",
        "annotationType": {"value": "symmetric_tolerance"},
        "symmetric_constraints": {
            "limit_mode": "relative_base",
            "operator": "lte",
            "ratio": 0.01,
        },
    }
    params = {
        "tolerance_kinds": ["symmetric_tolerance"],
        "upper_deviation_value": 0.05,
        "lower_deviation_value": -0.05,
    }
    results = check_symmetric_tolerance(rule, params)
    assert len(results) == 1
    assert results[0].skipped
    assert "基本尺寸" in results[0].message


def test_run_symmetric_tolerance_audit_integration():
    from audit_engine_service.audit.symmetric_tolerance_runner import run_symmetric_tolerance_audit

    parsed = [
        {
            "normalized_attribute_id": "dimension_tolerance",
            "attribute_id": "dimension_tolerance",
            "parse_ok": True,
            "annotation_id": "ann-sym-1",
            "params": {
                "tolerance_kinds": ["symmetric_tolerance"],
                "base_value": 100,
                "upper_deviation_value": 0.5,
                "lower_deviation_value": -0.5,
            },
        }
    ]
    rules = [
        {
            "id": "sym-rule",
            "dimensionType": "dimension_tolerance",
            "condition_kind": "symmetric_tolerance",
            "annotationType": {"value": "symmetric_tolerance"},
            "symmetric_constraints": {
                "limit_mode": "relative_base",
                "operator": "lte",
                "ratio": 0.01,
            },
        }
    ]
    out = run_symmetric_tolerance_audit(parsed, rules)
    assert len(out) == 1
    assert out[0]["annotation_id"] == "ann-sym-1"
    assert out[0].get("passed") is True
    assert not out[0].get("skipped")


def test_expand_drawing_asymmetric_tolerance_without_audit_item():
    rule = {
        "id": "asym1",
        "rule_category": "structured",
        "review_area": "drawing_area",
        "conditions": [
            {
                "dimensionType": "dimension_tolerance",
                "condition_kind": "asymmetric_tolerance",
                "annotationType": {"value": "asymmetric_tolerance"},
                "asymmetric_constraints": {
                    "limit_mode": "relative_param",
                    "left_operand": "upper_deviation_value",
                    "operator": "gt",
                    "right_operand": "lower_deviation_value",
                    "ratio": 1.0,
                },
            }
        ],
    }
    flat = expand_rules_for_drawing_audit([rule])
    assert len(flat) == 1
    assert flat[0]["condition_kind"] == "asymmetric_tolerance"


def test_asymmetric_tolerance_upper_gt_lower_pass():
    from audit_engine_service.audit.asymmetric_tolerance_check import check_asymmetric_tolerance

    rule = {
        "id": "asym-r1",
        "dimensionType": "dimension_tolerance",
        "condition_kind": "asymmetric_tolerance",
        "annotationType": {"value": "asymmetric_tolerance"},
        "asymmetric_constraints": {
            "limit_mode": "relative_param",
            "left_operand": "upper_deviation_value",
            "operator": "gt",
            "right_operand": "lower_deviation_value",
            "ratio": 1.0,
        },
    }
    params = {
        "tolerance_kinds": ["asymmetric_tolerance"],
        "upper_deviation_value": 0.1,
        "lower_deviation_value": -0.05,
    }
    results = check_asymmetric_tolerance(rule, params)
    assert len(results) == 1
    assert results[0].passed


def test_asymmetric_tolerance_upper_gt_lower_fail():
    from audit_engine_service.audit.asymmetric_tolerance_check import check_asymmetric_tolerance

    rule = {
        "id": "asym-r2",
        "dimensionType": "dimension_tolerance",
        "condition_kind": "asymmetric_tolerance",
        "annotationType": {"value": "asymmetric_tolerance"},
        "asymmetric_constraints": {
            "limit_mode": "relative_param",
            "left_operand": "upper_deviation_value",
            "operator": "gt",
            "right_operand": "lower_deviation_value",
            "ratio": 1.0,
        },
    }
    params = {
        "tolerance_kinds": ["asymmetric_tolerance"],
        "upper_deviation_value": -0.1,
        "lower_deviation_value": 0.05,
    }
    results = check_asymmetric_tolerance(rule, params)
    assert len(results) == 1
    assert not results[0].passed


def test_asymmetric_tolerance_abs_lower_lt_base_pass():
    from audit_engine_service.audit.asymmetric_tolerance_check import check_asymmetric_tolerance

    rule = {
        "id": "asym-r3",
        "dimensionType": "dimension_tolerance",
        "condition_kind": "asymmetric_tolerance",
        "annotationType": {"value": "asymmetric_tolerance"},
        "asymmetric_constraints": {
            "limit_mode": "relative_param",
            "left_operand": "lower_deviation_abs",
            "operator": "lt",
            "right_operand": "base_value",
            "ratio": 1.0,
        },
    }
    params = {
        "tolerance_kinds": ["asymmetric_tolerance"],
        "base_value": 50,
        "lower_deviation_value": -0.02,
    }
    results = check_asymmetric_tolerance(rule, params)
    assert len(results) == 1
    assert results[0].passed


def test_asymmetric_tolerance_absolute_mode_pass():
    from audit_engine_service.audit.asymmetric_tolerance_check import check_asymmetric_tolerance

    rule = {
        "id": "asym-r4",
        "dimensionType": "dimension_tolerance",
        "condition_kind": "asymmetric_tolerance",
        "annotationType": {"value": "asymmetric_tolerance"},
        "asymmetric_constraints": {
            "limit_mode": "absolute",
            "left_operand": "lower_deviation_abs",
            "operator": "lte",
            "absolute_value": 0.05,
        },
    }
    params = {
        "tolerance_kinds": ["asymmetric_tolerance"],
        "lower_deviation_value": -0.03,
    }
    results = check_asymmetric_tolerance(rule, params)
    assert len(results) == 1
    assert results[0].passed
    assert results[0].audit_item_id == "lower_deviation_abs"


def test_asymmetric_tolerance_audit_item_id_from_left_operand():
    from audit_engine_service.audit.asymmetric_tolerance_check import check_asymmetric_tolerance

    rule = {
        "id": "asym-r0",
        "dimensionType": "dimension_tolerance",
        "condition_kind": "asymmetric_tolerance",
        "annotationType": {"value": "asymmetric_tolerance"},
        "asymmetric_constraints": {
            "limit_mode": "absolute",
            "left_operand": "lower_deviation_value",
            "operator": "lt",
            "absolute_value": 0,
        },
    }
    params = {
        "tolerance_kinds": ["asymmetric_tolerance"],
        "lower_deviation_value": -0.02,
    }
    results = check_asymmetric_tolerance(rule, params)
    assert len(results) == 1
    assert results[0].audit_item_id == "lower_deviation_value"


def test_asymmetric_tolerance_decimal_places_match_pass():
    from audit_engine_service.audit.asymmetric_tolerance_check import check_asymmetric_tolerance

    rule = {
        "id": "asym-r5",
        "dimensionType": "dimension_tolerance",
        "condition_kind": "asymmetric_tolerance",
        "annotationType": {"value": "asymmetric_tolerance"},
        "asymmetric_constraints": {
            "limit_mode": "decimal_places_match",
            "when": "both_non_zero",
        },
    }
    params = {
        "tolerance_kinds": ["asymmetric_tolerance"],
        "upper_deviation_value": 0.05,
        "lower_deviation_value": -0.05,
        "upper_deviation": "+0.05",
        "lower_deviation": "-0.05",
    }
    results = check_asymmetric_tolerance(rule, params)
    assert len(results) == 1
    assert results[0].passed


def test_asymmetric_tolerance_decimal_places_skip_when_zero():
    from audit_engine_service.audit.asymmetric_tolerance_check import check_asymmetric_tolerance

    rule = {
        "id": "asym-r6",
        "dimensionType": "dimension_tolerance",
        "condition_kind": "asymmetric_tolerance",
        "annotationType": {"value": "asymmetric_tolerance"},
        "asymmetric_constraints": {
            "limit_mode": "decimal_places_match",
            "when": "both_non_zero",
        },
    }
    params = {
        "tolerance_kinds": ["asymmetric_tolerance"],
        "upper_deviation_value": 0.0,
        "lower_deviation_value": -0.05,
        "upper_deviation": "0",
        "lower_deviation": "-0.05",
    }
    results = check_asymmetric_tolerance(rule, params)
    assert len(results) == 1
    assert results[0].skipped


def test_symmetric_tolerance_audit_item_id():
    from audit_engine_service.audit.symmetric_tolerance_check import check_symmetric_tolerance

    rule = {
        "id": "sym-r1",
        "dimensionType": "dimension_tolerance",
        "condition_kind": "symmetric_tolerance",
        "symmetric_constraints": {
            "limit_mode": "relative_base",
            "operator": "lt",
            "ratio": 0.01,
        },
    }
    params = {
        "tolerance_kinds": ["symmetric_tolerance"],
        "base_value": 100,
        "upper_deviation_value": 0.05,
        "lower_deviation_value": -0.05,
    }
    results = check_symmetric_tolerance(rule, params)
    assert len(results) == 1
    assert results[0].audit_item_id == "upper_deviation_value"


def test_fit_tolerance_audit_item_id():
    from audit_engine_service.audit.fit_tolerance_check import check_fit_tolerance
    from audit_engine_service.audit.fit_tolerance_index import FitRecord, FitToleranceIndex

    rule = {
        "id": "fit-r1",
        "dimensionType": "dimension_tolerance",
        "condition_kind": "fit_tolerance",
        "fit_constraints": {
            "basis_system": "hole_basis",
            "fit_property": "transition",
        },
    }
    params = {
        "tolerance_kinds": ["fit_tolerance"],
        "hole_fit_code": "H7",
        "shaft_fit_code": "k6",
    }
    index = FitToleranceIndex([
        FitRecord(
            basis_system="hole_basis",
            basic_code="H7",
            mate_code="k6",
            fit_property="transition",
            preferred=True,
        )
    ])
    results = check_fit_tolerance(rule, params, index=index)
    assert len(results) == 1
    assert results[0].audit_item_id == "fit_property.transition"


def test_run_asymmetric_tolerance_audit_integration():
    from audit_engine_service.audit.asymmetric_tolerance_runner import run_asymmetric_tolerance_audit

    parsed = [
        {
            "normalized_attribute_id": "dimension_tolerance",
            "attribute_id": "dimension_tolerance",
            "parse_ok": True,
            "annotation_id": "ann-asym-1",
            "params": {
                "tolerance_kinds": ["asymmetric_tolerance"],
                "upper_deviation_value": 0.2,
                "lower_deviation_value": -0.1,
            },
        }
    ]
    rules = [
        {
            "id": "asym-rule",
            "dimensionType": "dimension_tolerance",
            "condition_kind": "asymmetric_tolerance",
            "annotationType": {"value": "asymmetric_tolerance"},
            "asymmetric_constraints": {
                "limit_mode": "relative_param",
                "left_operand": "upper_deviation_value",
                "operator": "gt",
                "right_operand": "lower_deviation_value",
                "ratio": 1.0,
            },
        }
    ]
    out = run_asymmetric_tolerance_audit(parsed, rules)
    assert len(out) == 1
    assert out[0]["annotation_id"] == "ann-asym-1"
    assert out[0]["audit_item_id"] == "upper_deviation_value"
    assert out[0].get("passed") is True
    assert not out[0].get("skipped")
