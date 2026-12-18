import sys
from io import BytesIO
from pathlib import Path

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from openpyxl import load_workbook

from drawing_review_service.models.rule_model import StructuredRule
from drawing_review_service.models.schemas import FewShotExample, RuleDefinition, RuleType, Severity
from drawing_review_service.rules.export import (
    build_rules_export_rows,
    build_rules_xlsx,
    rule_audit_prompt_export,
    rule_target_label,
    rule_type_export_label,
)


def _sample_rule(**overrides):
    data = {
        "rule_id": "rule_test_1",
        "name": "表面粗糙度标注检查",
        "rule_type": RuleType.KNOWN_ANNOTATION,
        "target_area_or_class": "surface_roughness",
        "audit_prompt": "检查表面粗糙度标注是否完整",
        "enabled": True,
        "severity": Severity.ERROR,
        "created_at": "2026-06-08T10:00:00+00:00",
        "few_shot_examples": {
            "positive": [FewShotExample(img_path="p.png", description="合格示例")],
            "negative": [],
        },
    }
    data.update(overrides)
    return RuleDefinition.from_dict(
        {
            **{k: (v.value if hasattr(v, "value") else v) for k, v in data.items() if k != "few_shot_examples"},
            "few_shot_examples": {
                "positive": [x.to_dict() for x in data["few_shot_examples"].get("positive", [])],
                "negative": [x.to_dict() for x in data["few_shot_examples"].get("negative", [])],
                "reference": [],
            },
        }
    )


def test_rule_target_label_for_annotation():
    rule = _sample_rule()
    assert rule_target_label(rule) == "表面粗糙度"


def test_build_rules_export_rows():
    rows = build_rules_export_rows([_sample_rule()])
    assert len(rows) == 1
    assert rows[0]["name"] == "表面粗糙度标注检查"
    assert rows[0]["rule_type"] == "标注信息"
    assert rows[0]["positive_count"] == 1
    assert "合格示例" in rows[0]["positive_descriptions"]


def test_build_rules_xlsx_has_headers_and_data():
    content = build_rules_xlsx([_sample_rule()])
    wb = load_workbook(BytesIO(content))
    ws = wb.active
    assert ws.title == "审核规则"
    assert ws.cell(row=1, column=1).value == "规则ID"
    assert ws.cell(row=2, column=2).value == "表面粗糙度标注检查"
    assert ws.max_row == 2


def test_build_rules_export_rows_structured_rule():
    rule = StructuredRule.from_dict(
        {
            "rule_id": "struct_1",
            "name": "尺寸公差检查",
            "review_area": "drawing_area",
            "severity": "ERROR",
            "conditions": [{"dimensionType": {"id": "linear", "label_zh": "线性"}}],
        }
    )
    rows = build_rules_export_rows([rule])
    assert len(rows) == 1
    assert rows[0]["rule_type"] == "结构化"
    assert rows[0]["positive_count"] == 0
    assert rule_type_export_label(rule) == "结构化"
    content = build_rules_xlsx([rule])
    assert len(content) > 100


def test_structured_rule_audit_prompt_from_natural_language():
    rule = StructuredRule.from_dict(
        {
            "rule_id": "struct_nl",
            "name": "直径审核",
            "review_area": "drawing_area",
            "severity": "ERROR",
            "conditions": [{"natural_language": "绘图区的直径标注，直径 大于 10"}],
        }
    )
    assert rule_audit_prompt_export(rule) == "绘图区的直径标注，直径 大于 10"
    rows = build_rules_export_rows([rule])
    assert rows[0]["audit_prompt"] == "绘图区的直径标注，直径 大于 10"
