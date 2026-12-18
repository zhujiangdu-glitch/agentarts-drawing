"""规则父类/子类模型兼容测试。"""

from __future__ import annotations

import sys
from pathlib import Path

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from drawing_review_service.models.rule_model import (
    NaturalLanguageRule,
    RuleCategory,
    StructuredRule,
    rule_from_dict,
)


def test_legacy_nl_json_loads_without_batch_fields():
    rule = rule_from_dict(
        {
            "rule_id": "r1",
            "name": "标题栏",
            "rule_type": "TEXT_AREA",
            "target_area_or_class": "title_block",
            "audit_prompt": "检查图号",
            "enabled": True,
            "severity": "ERROR",
            "batch_size": 1,
            "audit_conditions": [],
            "version": 1,
            "package_id": "all_rules",
            "drawing_formats": ["PDF"],
        }
    )
    assert isinstance(rule, NaturalLanguageRule)
    assert rule.rule_category == RuleCategory.NATURAL_LANGUAGE
    assert rule.review_area == "title_block"
    assert rule.text_audit_grain == "area"
    dumped = rule.to_dict()
    assert "batch_size" not in dumped
    assert "audit_conditions" not in dumped
    assert "review_scope" not in dumped
    assert dumped["text_audit_grain"] == "area"
    assert dumped["rule_category"] == "natural_language"


def test_text_audit_grain_item():
    rule = rule_from_dict(
        {
            "rule_id": "r2",
            "name": "明细",
            "rule_type": "TEXT_AREA",
            "target_area_or_class": "bom",
            "audit_prompt": "逐行检查",
            "text_audit_grain": "item",
        }
    )
    assert rule.text_audit_grain == "item"


def test_text_audit_grain_item_title_block():
    rule = rule_from_dict(
        {
            "rule_id": "r_title_item",
            "name": "标题栏字段",
            "rule_type": "TEXT_AREA",
            "target_area_or_class": "title_block",
            "audit_prompt": "检查图号",
            "text_audit_grain": "item",
            "property": "图号",
        }
    )
    rule.validate()
    assert rule.text_audit_grain == "item"
    assert rule.review_area == "title_block"
    assert rule.property == "图号"
    assert rule.to_dict()["property"] == "图号"


def test_title_block_item_default_property_all():
    rule = rule_from_dict(
        {
            "rule_id": "r_all",
            "name": "标题栏全部",
            "rule_type": "TEXT_AREA",
            "target_area_or_class": "title_block",
            "audit_prompt": "必填",
            "text_audit_grain": "item",
        }
    )
    rule.validate()
    assert rule.property == "__all__"


def test_additional_block_item_property_persists():
    rule = rule_from_dict(
        {
            "rule_id": "r_add",
            "name": "附加栏字段",
            "rule_type": "TEXT_AREA",
            "target_area_or_class": "additional_block",
            "review_area": "additional_block",
            "audit_prompt": "检查底图总号",
            "text_audit_grain": "item",
            "property": "底图总号",
        }
    )
    rule.validate()
    assert rule.property == "底图总号"
    assert rule.to_dict()["property"] == "底图总号"

    # 兼容展示文案误写入
    rule2 = rule_from_dict(
        {
            "rule_id": "r_add2",
            "name": "附加栏字段2",
            "rule_type": "TEXT_AREA",
            "target_area_or_class": "additional_block",
            "audit_prompt": "检查",
            "text_audit_grain": "item",
            "property": "additional_block - 旧底图总号",
        }
    )
    rule2.validate()
    assert rule2.property == "旧底图总号"
    assert rule2.to_dict()["property"] == "旧底图总号"


def test_structured_rule_requires_conditions():
    rule = StructuredRule.from_dict(
        {
            "rule_id": "s1",
            "name": "半径",
            "review_area": "drawing_area",
            "conditions": [{"dimensionType": "radius", "natural_language": "半径存在", "schema_version": 1}],
        }
    )
    rule.validate()
    assert rule.rule_category == RuleCategory.STRUCTURED
    assert len(rule.to_dict()["conditions"]) == 1
    assert "review_scope" not in rule.to_dict()
    assert rule.to_dict()["text_audit_grain"] == "area"
