# -*- coding: utf-8 -*-
"""解析 reason 面向用户中文文案。"""

from __future__ import annotations

from drawing_review_service.rules.nl_rule_parse.drawing_validate import (
    validate_and_build_drawing_condition,
)
from drawing_review_service.rules.nl_rule_parse.user_facing import sanitize_llm_reason_zh


def test_sanitize_llm_reason_rejects_english_technical() -> None:
    raw = (
        "对应schema中粗糙度大小字段，类型为float，可使用eq运算符，值为1.6。"
    )
    assert sanitize_llm_reason_zh(raw) == ""


def test_drawing_full_parse_reason_from_condition_not_llm() -> None:
    llm = {
        "status": "full",
        "reason": (
            "用户明确要求表面粗糙度的数值必须为1.6，对应schema中"
            "「粗糙度大小」字段，类型为float，可使用eq运算符，值为1.6。"
        ),
        "missing": [],
        "slots": {
            "dimension_type_id": "roughness",
            "param_id": "roughness_value",
            "audit_item_id": "roughness_value",
            "operator": "eq",
            "value": 1.6,
        },
    }
    dim_type = {
        "id": "roughness",
        "label_zh": "表面粗糙度",
        "parameters": [
            {
                "id": "roughness_value",
                "label_zh": "粗糙度大小",
                "kind": "field",
                "level": 1,
                "type": "float",
            },
        ],
    }
    ops = [{"id": "eq", "label_zh": "等于", "types": ["float", "number"]}]
    result = validate_and_build_drawing_condition(
        llm,
        dim_type=dim_type,
        operators=ops,
        preflight={"parse_mode": "simple", "dimension_type_id": "roughness"},
    )
    assert result["status"] == "full"
    reason = result["reason"]
    assert "schema" not in reason.lower()
    assert "float" not in reason.lower()
    assert "eq" not in reason.lower()
    assert "粗糙度大小" in reason
    assert "1.6" in reason
