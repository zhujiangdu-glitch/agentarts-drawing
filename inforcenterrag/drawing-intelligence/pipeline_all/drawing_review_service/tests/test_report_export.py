import sys
from pathlib import Path

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from drawing_review_service.report.export import (
    attachment_content_disposition,
    build_audit_detail_rows,
    build_report_export_rows,
    parse_pass_summary_rows,
    report_export_filename,
)
from drawing_review_service.report.display_labels import (
    audit_status_display,
    build_audit_item_label_index,
    field_name_display,
    result_target_display,
    rule_type_display,
)
from drawing_review_service.models.schemas import AuditResult, JobStatus, ReviewJob, ReviewReport


def test_parse_pass_summary_with_multiple_annotations():
    summary = (
        "经审核，两处标注均符合规则：ann_00002（Φ23）符合要求；"
        "ann_00003（Φ15）上下偏差关系正确。"
    )
    rows = parse_pass_summary_rows(summary)
    assert len(rows) == 2
    assert rows[0]["annotation_id"] == "ann_00002"
    assert rows[1]["annotation_id"] == "ann_00003"
    assert "两处标注" in rows[0]["reason"]


def test_build_audit_detail_rows_fail():
    result = {
        "audit_status": "FAIL",
        "issue_list": [
            {
                "annotation_id": "ann_00009",
                "reason": "格式不符合要求",
            }
        ],
    }
    rows = build_audit_detail_rows(result)
    assert len(rows) == 1
    assert rows[0]["annotation_id"] == "ann_00009"
    assert rows[0]["item_status"] == "FAIL"


def test_build_audit_detail_rows_from_item_details():
    result = {
        "audit_status": "FAIL",
        "item_details": [
            {
                "annotation_id": "ann_00001",
                "item_status": "FAIL",
                "reason": "上偏差小于下偏差",
            },
            {
                "annotation_id": "ann_00005",
                "item_status": "FAIL",
                "reason": "符号不符合要求",
            },
        ],
    }
    rows = build_audit_detail_rows(result)
    assert len(rows) == 2
    assert rows[1]["annotation_id"] == "ann_00005"


def test_attachment_content_disposition_ascii_fallback():
    header = attachment_content_disposition("审核报告_测试图.xlsx")
    assert "filename=" in header
    assert "filename*=UTF-8''" in header
    assert "%" in header  # URL-encoded Chinese


def test_build_audit_detail_rows_text_fail():
    """文本 area：无 item_details 时不按 issue 拆多行，整区一行。"""
    result = {
        "rule_type": "TEXT_AREA",
        "audit_status": "FAIL",
        "target": "title_block",
        "issue_list": [
            {"field_name": "护罩", "reason": "value 为 null"},
            {"field_name": "设计", "reason": "value 为 null"},
        ],
        "audit_summary": "标题栏缺少必填",
    }
    rows = build_audit_detail_rows(result)
    assert len(rows) == 1
    assert rows[0]["field_name"] == ""
    assert rows[0]["item_status"] == "FAIL"
    assert "护罩" in rows[0]["reason"] and "设计" in rows[0]["reason"]


class _PkgStore:
    def get_package(self, package_id: str):
        names = {
            "pkg_a": {"package_id": "pkg_a", "name": "蜂巢-明细栏审核规则包"},
            "pkg_b": {"package_id": "pkg_b", "name": "PDF-结构化规则-测试"},
        }
        return names.get(package_id)


def test_report_export_filename_with_task_name():
    job = ReviewJob(
        job_id="j1",
        image_path="/tmp/DCF-03-007.dwg",
        rule_ids=["r1"],
        task_name="审图任务001",
        source_filename="DCF-03-007.dwg",
        package_ids=["pkg_a", "pkg_b"],
        status=JobStatus.DONE,
        report=ReviewReport(overall_status="PASS", results=[], summary={}),
    )
    name = report_export_filename(job, _PkgStore(), export_date="20260907")
    assert name == "审图任务001_DCF-03-007.dwg_蜂巢-明细栏审核规则包-PDF-结构化规则-测试_20260907.xlsx"


def test_report_export_filename_fallback_task_name_to_full_filename():
    job = ReviewJob(
        job_id="j1",
        image_path="/tmp/DCF-03-007.dwg",
        rule_ids=["r1"],
        task_name="",
        source_filename="DCF-03-007.dwg",
        package_ids=["pkg_a"],
        status=JobStatus.DONE,
        report=ReviewReport(overall_status="PASS", results=[], summary={}),
    )
    name = report_export_filename(job, _PkgStore(), export_date="20260907")
    assert name == "DCF-03-007.dwg_DCF-03-007.dwg_蜂巢-明细栏审核规则包_20260907.xlsx"


def test_rule_type_display():
    assert rule_type_display("TEXT_AREA") == "文本"
    assert rule_type_display("KNOWN_ANNOTATION") == "标注信息"


def test_audit_status_display():
    assert audit_status_display("PASS") == "通过"
    assert audit_status_display("fail") == "失败"


def test_field_name_display_drawing_parameter():
    index = build_audit_item_label_index()
    assert index.get("diameter_value") == "直径"
    assert field_name_display("diameter_value", index) == "直径"


def test_field_name_display_with_row_prefix():
    index = build_audit_item_label_index()
    assert field_name_display("row:2 font_size", index) == "row:2 字高"
    assert field_name_display("第 2 行 font_size", index) == "第 2 行 字高"


def test_field_name_display_chinese_unchanged():
    index = build_audit_item_label_index()
    assert field_name_display("图号", index) == "图号"
    assert field_name_display("护罩", index) == "护罩"


def test_field_name_display_tolerance_operands():
    index = build_audit_item_label_index()
    assert field_name_display("lower_deviation_value", index) == "下偏差（数值）"
    assert field_name_display("upper_deviation_value", index) == "上偏差（数值）"
    assert field_name_display("fit_property.transition", index) == "过渡配合"
    assert field_name_display("fit_basis_system.hole_basis", index) == "基孔制"
    assert field_name_display("fit_preferred", index) == "国标优选配合"


def test_result_target_display_text_area():
    assert result_target_display("title_block", rule_type="TEXT_AREA") == "标题栏"


def test_build_report_export_rows_localized():
    job = ReviewJob(
        job_id="j1",
        image_path="/tmp/test.png",
        rule_ids=["r1"],
        source_filename="test.png",
        status=JobStatus.DONE,
        report=ReviewReport(
            overall_status="FAIL",
            results=[
                AuditResult(
                    rule_id="r1",
                    rule_name="直径值检查",
                    rule_type="KNOWN_ANNOTATION",
                    target="diameter",
                    severity="ERROR",
                    audit_status="FAIL",
                    item_details=[
                        {
                            "annotation_id": "ann_00001",
                            "field_name": "diameter_value",
                            "item_status": "FAIL",
                            "reason": "不符合要求",
                        }
                    ],
                )
            ],
            summary={"total_rules": 1, "passed": 0, "failed": 1},
        ),
    )
    rows = build_report_export_rows(job)
    assert len(rows) == 1
    assert rows[0]["rule_type"] == "标注信息"
    assert rows[0]["target"] == "直径标注"
    assert rows[0]["field_name"] == "直径"
    assert rows[0]["rule_status"] == "失败"
    assert rows[0]["item_status"] == "失败"
