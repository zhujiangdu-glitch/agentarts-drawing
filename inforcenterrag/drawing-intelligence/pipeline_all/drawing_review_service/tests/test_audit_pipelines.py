from unittest.mock import MagicMock

from drawing_review_service.audit.dispatcher import AuditDispatcher
from drawing_review_service.audit.text_pipeline import run_text_audit
from drawing_review_service.audit.vision_pipeline import run_vision_audit
from drawing_review_service.models.schemas import (
    AnnotationRecord,
    RuleDefinition,
    RuleType,
    TextAreaData,
    UnifiedDrawingModel,
)


def test_text_audit_pass():
    rule = RuleDefinition(
        rule_id="r1",
        name="图号",
        rule_type=RuleType.TEXT_AREA,
        target_area_or_class="title_block",
        audit_prompt="检查图号",
    )
    drawing = UnifiedDrawingModel(
        drawing_id="d1",
        image_path="/tmp/x.png",
        text_areas=TextAreaData(title_block=[{"label": "图号", "value": "PSW-01"}]),
        annotations=[],
    )
    llm = MagicMock()
    llm.chat_json.return_value = {
        "audit_status": "PASS",
        "audit_summary": "图号字段存在且非空",
        "issue_list": [],
    }
    result = run_text_audit(rule, drawing, llm)
    assert result.audit_status == "PASS"
    assert result.audit_summary


def test_vision_audit_no_targets():
    rule = RuleDefinition(
        rule_id="r2",
        name="gdt",
        rule_type=RuleType.KNOWN_ANNOTATION,
        target_area_or_class="gdt",
        audit_prompt="检查",
    )
    drawing = UnifiedDrawingModel(
        drawing_id="d1",
        image_path="/tmp/x.png",
        text_areas=TextAreaData(),
        annotations=[],
    )
    vlm = MagicMock()
    result = run_vision_audit(rule, drawing, vlm)
    assert result.audit_status == "PASS"
    vlm.audit_batch.assert_not_called()


def test_vision_audit_one_call_per_annotation():
    rule = RuleDefinition(
        rule_id="r3",
        name="roughness",
        rule_type=RuleType.KNOWN_ANNOTATION,
        target_area_or_class="surface_roughness",
        audit_prompt="检查粗糙度",
    )
    drawing = UnifiedDrawingModel(
        drawing_id="d1",
        image_path="/tmp/x.png",
        text_areas=TextAreaData(),
        annotations=[
            AnnotationRecord(
                annotation_id=f"ann_{i:05d}",
                source="YOLO",
                class_name="roughness",
                bbox=[0, 0, 10, 10],
                region="drawing#1",
                content="Ra1.6",
                crop_path=f"/tmp/crop_{i}.png",
                attribute_ids=["surface_roughness"],
            )
            for i in range(1, 4)
        ],
    )
    vlm = MagicMock()
    vlm.audit_batch.return_value = {
        "audit_status": "PASS",
        "item_results": [{"annotation_id": "ann_00001", "status": "PASS", "reason": "ok"}],
        "issue_list": [],
    }
    run_vision_audit(rule, drawing, vlm)
    assert vlm.audit_batch.call_count == 3
    for call in vlm.audit_batch.call_args_list:
        crop_paths = call.args[2]
        assert len(crop_paths) <= 1


def test_vision_audit_parallel_workers():
    rule = RuleDefinition(
        rule_id="r4",
        name="roughness",
        rule_type=RuleType.KNOWN_ANNOTATION,
        target_area_or_class="surface_roughness",
        audit_prompt="检查粗糙度",
    )
    drawing = UnifiedDrawingModel(
        drawing_id="d1",
        image_path="/tmp/x.png",
        text_areas=TextAreaData(),
        annotations=[
            AnnotationRecord(
                annotation_id=f"ann_{i:05d}",
                source="YOLO",
                class_name="roughness",
                bbox=[0, 0, 10, 10],
                region="drawing#1",
                content="Ra1.6",
                crop_path=f"/tmp/crop_{i}.png",
                attribute_ids=["surface_roughness"],
            )
            for i in range(1, 5)
        ],
    )
    vlm = MagicMock()
    vlm.audit_batch.return_value = {
        "audit_status": "PASS",
        "item_results": [{"annotation_id": "ann_00001", "status": "PASS", "reason": "ok"}],
        "issue_list": [],
    }
    result = run_vision_audit(rule, drawing, vlm, max_workers=3)
    assert vlm.audit_batch.call_count == 4
    assert result.batch_count == 4


def test_dispatcher_runs_both_types():
    text_rule = RuleDefinition(
        rule_id="t1",
        name="text",
        rule_type=RuleType.TEXT_AREA,
        target_area_or_class="bom",
        audit_prompt="x",
    )
    ann_rule = RuleDefinition(
        rule_id="a1",
        name="ann",
        rule_type=RuleType.KNOWN_ANNOTATION,
        target_area_or_class="hole",
        audit_prompt="y",
    )
    reg = MagicMock()
    reg.get_rule.side_effect = lambda rid: {"t1": text_rule, "a1": ann_rule}.get(rid)

    llm = MagicMock()
    llm.chat_json.return_value = {"audit_status": "PASS", "issue_list": []}
    vlm = MagicMock()

    drawing = UnifiedDrawingModel(
        drawing_id="d1",
        image_path="/tmp/x.png",
        text_areas=TextAreaData(bom=[]),
        annotations=[
            AnnotationRecord(
                annotation_id="ann_00001",
                source="YOLO",
                class_name="hole",
                bbox=[0, 0, 10, 10],
                region="drawing#1",
                content="test",
                crop_path="/tmp/crop.png",
            )
        ],
    )

    vlm.audit_batch.return_value = {"audit_status": "FAIL", "issue_list": [{"annotation_id": "ann_00001", "reason": "bad"}]}

    report = AuditDispatcher(reg, llm, vlm).run_rules(drawing, ["t1", "a1"])
    assert report.summary["total_rules"] == 2
    assert report.overall_status == "FAIL"
