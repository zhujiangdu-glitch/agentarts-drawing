import sys
from io import BytesIO
from pathlib import Path

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from openpyxl import load_workbook

from drawing_review_service.models.schemas import (
    AnnotationRecord,
    AuditResult,
    JobStatus,
    ReviewJob,
    ReviewReport,
    RuleType,
    Severity,
    TextAreaData,
    UnifiedDrawingModel,
)
from drawing_review_service.report.task_export import build_task_audit_detail_rows, build_task_export_xlsx
from drawing_review_service.rules.registry import RuleRegistry


def _sample_job(**overrides) -> ReviewJob:
    drawing = UnifiedDrawingModel(
        drawing_id="d1",
        image_path="/tmp/a.png",
        text_areas=TextAreaData(technical_requirements=["要求1"]),
        annotations=[
            AnnotationRecord(
                annotation_id="ann_00001",
                source="YOLO",
                class_name="roughness",
                bbox=[1, 2, 3, 4],
                region="main",
                content="Ra1.6",
                crop_path="",
                attribute_ids=["surface_roughness"],
                attributes_zh="表面粗糙度",
            )
        ],
    )
    report = ReviewReport(
        overall_status="PASS",
        results=[
            AuditResult(
                rule_id="rule_1",
                rule_name="测试规则",
                rule_type=RuleType.KNOWN_ANNOTATION.value,
                target="surface_roughness",
                severity=Severity.WARNING.value,
                audit_status="PASS",
                item_details=[
                    {
                        "annotation_id": "ann_00001",
                        "item_status": "PASS",
                        "reason": "符合要求",
                    }
                ],
            )
        ],
        summary={"total_rules": 1, "passed": 1, "failed": 0},
    )
    job = ReviewJob(
        job_id="job_test_1",
        image_path="/tmp/a.png",
        rule_ids=["rule_1"],
        status=JobStatus.DONE,
        source_filename="a.png",
        task_name="测试任务",
        drawing=drawing,
        report=report,
        created_at="2026-06-09T10:00:00+00:00",
    )
    for key, val in overrides.items():
        setattr(job, key, val)
    return job


def test_build_task_audit_detail_rows_includes_rule_and_annotation(tmp_path):
    rules_dir = tmp_path / "rules"
    rules_dir.mkdir()
    registry = RuleRegistry(rules_dir)
    registry.create_rule(
        name="测试规则",
        rule_type=RuleType.KNOWN_ANNOTATION,
        target_area_or_class="surface_roughness",
        audit_prompt="检查表面粗糙度数值",
        severity=Severity.WARNING,
    )
    rule_id = registry.list_rules()[0].rule_id
    job = _sample_job()
    job.report.results[0].rule_id = rule_id

    rows = build_task_audit_detail_rows([job], registry)
    assert len(rows) == 1
    assert rows[0]["rule_name"] == "测试规则"
    assert "检查表面粗糙度数值" in rows[0]["audit_prompt"]
    assert rows[0]["ann_content"] == "Ra1.6"


def test_build_task_export_xlsx_structured_rule(tmp_path):
    rules_dir = tmp_path / "rules"
    rules_dir.mkdir()
    registry = RuleRegistry(rules_dir)
    rule = registry.create_structured_rule(
        name="尺寸公差检查",
        review_area="drawing_area",
        conditions=[{"natural_language": "检查线性尺寸公差", "dimensionType": {"id": "linear"}}],
        severity="ERROR",
    )
    job = _sample_job()
    job.report.results[0].rule_id = rule.rule_id
    job.report.results[0].rule_name = rule.name

    content = build_task_export_xlsx([job], registry)
    wb = load_workbook(BytesIO(content))
    assert wb["审核明细"].cell(row=2, column=7).value == "标注信息"


def test_build_task_export_xlsx_has_four_sheets(tmp_path):
    rules_dir = tmp_path / "rules"
    rules_dir.mkdir()
    registry = RuleRegistry(rules_dir)
    content = build_task_export_xlsx([_sample_job()], registry)
    wb = load_workbook(BytesIO(content))
    assert wb.sheetnames == ["任务概览", "解析-文本", "解析-标注", "审核明细"]
    assert wb["任务概览"].cell(row=2, column=1).value == "测试任务"
    assert wb["解析-标注"].cell(row=2, column=4).value == "ann_00001"
