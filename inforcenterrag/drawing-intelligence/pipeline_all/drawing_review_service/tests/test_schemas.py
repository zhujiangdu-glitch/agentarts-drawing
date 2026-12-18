import pytest

from drawing_review_service.models.schemas import RuleDefinition, RuleType, TextAreaData


def test_text_rule_validation():
    rule = RuleDefinition(
        rule_id="r1",
        name="test",
        rule_type=RuleType.TEXT_AREA,
        target_area_or_class="title_block",
        audit_prompt="check",
    )
    rule.validate()


def test_invalid_text_area_raises():
    rule = RuleDefinition(
        rule_id="r1",
        name="test",
        rule_type=RuleType.TEXT_AREA,
        target_area_or_class="invalid",
        audit_prompt="check",
    )
    with pytest.raises(ValueError):
        rule.validate()


def test_text_area_data_get():
    ta = TextAreaData(title_block=[{"label": "图号", "value": "A1"}])
    assert ta.get_area("title_block")[0]["label"] == "图号"


def test_audit_issue_from_dict_row_index():
    from drawing_review_service.models.schemas import AuditIssue, ReviewReport

    issue = AuditIssue.from_dict(
        {
            "field_name": "row:1 备注",
            "reason": "为空",
            "target_area": "bom",
            "row_index": 1,
        }
    )
    assert issue.field_index == 1
    assert issue.item_ref == "row:1"
    assert issue.reason == "为空"

    report = ReviewReport.from_dict(
        {
            "overall_status": "FAIL",
            "results": [
                {
                    "rule_id": "r1",
                    "rule_name": "明细栏备注",
                    "rule_type": "TEXT_AREA",
                    "target": "bom",
                    "severity": "ERROR",
                    "audit_status": "FAIL",
                    "issue_list": [
                        {
                            "field_name": "row:1 备注",
                            "reason": "为空",
                            "target_area": "bom",
                            "item_ref": "row:1",
                            "field_index": 1,
                        }
                    ],
                    "item_details": [
                        {"status": "FAIL", "message": "为空", "item_ref": "row:1"}
                    ],
                    "audit_summary": "未通过",
                }
            ],
            "summary": {"total_rules": 1, "passed": 0, "failed": 1},
        }
    )
    assert report.results[0].issue_list[0].item_ref == "row:1"
