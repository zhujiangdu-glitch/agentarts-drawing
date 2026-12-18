from drawing_review_service.rules.conditions import effective_audit_prompt, format_audit_conditions


def test_format_audit_conditions_title_block():
    text = format_audit_conditions([
        {"area": "title_block", "property": "图号", "operator": "eq", "value": "A-001"},
    ])
    assert "标题栏" in text
    assert "图号" in text
    assert "等于" in text
    assert "A-001" in text


def test_effective_audit_prompt_merges_free_text():
    merged = effective_audit_prompt("自由描述", [
        {"area": "technical_requirements", "operator": "contains", "value": "粗糙度"},
    ])
    assert "自由描述" in merged
    assert "技术要求" in merged
    assert "粗糙度" in merged


def test_format_audit_conditions_drawing_area_v2():
    text = format_audit_conditions([
        {
            "area": "drawing_area",
            "schema_version": 2,
            "natural_language": "绘图区的形位公差，框格数量 等于 1",
        },
    ])
    assert "形位公差" in text
    assert "框格数量" in text
