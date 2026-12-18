from unittest.mock import MagicMock

from drawing_review_service.audit.dispatcher import AuditDispatcher, _apply_modification_suggestion
from drawing_review_service.models.schemas import AuditResult, RuleDefinition, RuleType


def test_apply_modification_suggestion_on_fail():
    rule = RuleDefinition(
        rule_id="r1",
        name="测试",
        rule_type=RuleType.TEXT_AREA,
        target_area_or_class="title_block",
        audit_prompt="检查",
        modification_suggestion="请按标准修改标题栏图号",
    )
    result = AuditResult(
        rule_id="r1",
        rule_name="测试",
        rule_type="TEXT_AREA",
        target="title_block",
        severity="WARNING",
        audit_status="FAIL",
        audit_summary="模型原始说明",
    )
    out = _apply_modification_suggestion(result, rule)
    assert out.modification_suggestion == "请按标准修改标题栏图号"
    assert out.audit_summary == "请按标准修改标题栏图号"


def test_apply_modification_suggestion_skip_on_pass():
    rule = RuleDefinition(
        rule_id="r1",
        name="测试",
        rule_type=RuleType.TEXT_AREA,
        target_area_or_class="title_block",
        audit_prompt="检查",
        modification_suggestion="请修改",
    )
    result = AuditResult(
        rule_id="r1",
        rule_name="测试",
        rule_type="TEXT_AREA",
        target="title_block",
        severity="WARNING",
        audit_status="PASS",
    )
    out = _apply_modification_suggestion(result, rule)
    assert not out.modification_suggestion
