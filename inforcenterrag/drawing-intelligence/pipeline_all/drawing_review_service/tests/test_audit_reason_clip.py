from drawing_review_service.models.schemas import AuditIssue, AuditResult
from audit_model_service.audit.clients import clip_audit_result, clip_audit_text


def test_clip_audit_text_keeps_short():
    assert clip_audit_text("标题栏材料合格", 150) == "标题栏材料合格"


def test_clip_audit_text_truncates_to_limit():
    text = "甲" * 200
    out = clip_audit_text(text, 150)
    assert len(out) == 150
    assert out.endswith("…")
    assert out[:149] == "甲" * 149


def test_clip_audit_text_zero_means_unlimited():
    text = "乙" * 300
    assert clip_audit_text(text, 0) == text


def test_clip_audit_result_summary_and_issues():
    result = AuditResult(
        rule_id="r1",
        rule_name="材料",
        rule_type="TEXT_AREA",
        target="title_block",
        severity="ERROR",
        audit_status="FAIL",
        issue_list=[AuditIssue(field_name="MATERIAL", reason="丙" * 180)],
        item_details=[{"annotation_id": "a1", "reason": "丁" * 180}],
        audit_summary="戊" * 180,
    )
    out = clip_audit_result(result, 150)
    assert len(out.audit_summary) == 150
    assert len(out.issue_list[0].reason) == 150
    assert len(out.item_details[0]["reason"]) == 150
