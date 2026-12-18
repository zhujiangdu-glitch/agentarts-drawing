# -*- coding: utf-8 -*-
"""report_map 行级定位与模型审核对齐。"""

from __future__ import annotations

from audit_engine_service.report_map import aggregate_engine_results


def test_skipped_items_appear_in_item_details():
    rules_by_id = {
        "r1": {
            "rule_id": "r1",
            "name": "明细栏备注",
            "review_area": "bom",
        }
    }
    engine_results = [
        {
            "rule_id": "r1",
            "review_area": "bom",
            "audit_item_id": "备注",
            "passed": False,
            "skipped": True,
            "message": "明细栏区域不存在，跳过",
        }
    ]
    out = aggregate_engine_results(rules_by_id=rules_by_id, engine_results=engine_results)
    assert out[0]["audit_status"] == "SKIP"
    assert len(out[0]["item_details"]) == 1
    assert out[0]["item_details"][0]["item_status"] == "SKIP"
    assert "跳过" in out[0]["item_details"][0]["message"]


def test_mixed_pass_and_skip_shows_both_rows():
    rules_by_id = {
        "r1": {
            "rule_id": "r1",
            "name": "垂直度",
            "review_area": "drawing_area",
            "conditions": [{"dimensionType": {"id": "geometric_tolerance"}}],
        }
    }
    engine_results = [
        {
            "rule_id": "r1",
            "passed": True,
            "skipped": False,
            "message": "通过",
            "annotation_id": "ann_00001",
        },
        {
            "rule_id": "r1",
            "passed": False,
            "skipped": True,
            "message": "标注类型不匹配",
            "annotation_id": "ann_00002",
        },
    ]
    out = aggregate_engine_results(rules_by_id=rules_by_id, engine_results=engine_results)
    assert out[0]["audit_status"] == "PASS"
    statuses = {d["item_status"] for d in out[0]["item_details"]}
    assert statuses == {"PASS", "SKIP"}

    rules_by_id = {
        "r1": {
            "rule_id": "r1",
            "name": "明细栏备注",
            "review_area": "bom",
            "conditions": [{"property": "备注"}],
        }
    }
    engine_results = [
        {
            "rule_id": "r1",
            "review_area": "bom",
            "audit_item_id": "备注",
            "passed": False,
            "skipped": False,
            "row_index": 1,
            "message": "第 2 行：备注 为空",
        }
    ]
    out = aggregate_engine_results(rules_by_id=rules_by_id, engine_results=engine_results)
    issue = out[0]["issue_list"][0]
    assert "row_index" not in issue
    assert issue["item_ref"] == "row:1"
    assert issue["field_index"] == 1
    detail = out[0]["item_details"][0]
    assert "row_index" not in detail
    assert detail["item_ref"] == "row:1"


def test_asymmetric_tolerance_field_name_from_left_operand():
    rules_by_id = {
        "59e98a8550a8": {
            "rule_id": "59e98a8550a8",
            "name": "下偏差数值小于0",
            "review_area": "drawing_area",
        }
    }
    engine_results = [
        {
            "rule_id": "59e98a8550a8",
            "review_area": "drawing_area",
            "audit_item_id": "lower_deviation_value",
            "passed": False,
            "skipped": False,
            "message": "非对称公差 下偏差数值 0.05 不满足下偏差数值小于0",
            "annotation_id": "ann_00003",
            "dimension_type_id": "dimension_tolerance",
        }
    ]
    out = aggregate_engine_results(rules_by_id=rules_by_id, engine_results=engine_results)
    detail = out[0]["item_details"][0]
    assert detail["field_name"] == "lower_deviation_value"
    assert detail["annotation_id"] == "ann_00003"
    assert detail.get("reason")


def test_symmetric_tolerance_field_name_in_report():
    rules_by_id = {
        "0711f8554b2f": {
            "rule_id": "0711f8554b2f",
            "name": "对称公差",
            "review_area": "drawing_area",
        }
    }
    engine_results = [
        {
            "rule_id": "0711f8554b2f",
            "audit_item_id": "upper_deviation_value",
            "passed": True,
            "skipped": False,
            "message": "通过",
            "annotation_id": "ann_00010",
        }
    ]
    out = aggregate_engine_results(rules_by_id=rules_by_id, engine_results=engine_results)
    detail = out[0]["item_details"][0]
    assert detail["field_name"] == "upper_deviation_value"


def test_fit_tolerance_field_name_in_report():
    rules_by_id = {
        "f5d79330d62e": {
            "rule_id": "f5d79330d62e",
            "name": "基孔制过渡配合",
            "review_area": "drawing_area",
        }
    }
    engine_results = [
        {
            "rule_id": "f5d79330d62e",
            "audit_item_id": "fit_property.transition",
            "passed": False,
            "skipped": False,
            "message": "不满足过渡配合",
            "annotation_id": "ann_00011",
        }
    ]
    out = aggregate_engine_results(rules_by_id=rules_by_id, engine_results=engine_results)
    detail = out[0]["item_details"][0]
    assert detail["field_name"] == "fit_property.transition"
