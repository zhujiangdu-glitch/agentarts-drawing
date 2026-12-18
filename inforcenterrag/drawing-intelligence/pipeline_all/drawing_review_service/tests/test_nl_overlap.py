"""自然语言规则重复/冲突检测单测（字面 + 语义 stub）。"""

from __future__ import annotations

from drawing_review_service.rules.nl_overlap import check_nl_rule_overlap, normalize_rule_name
from drawing_review_service.rules.nl_overlap_semantic import (
    filter_reportable_relations,
    parse_semantic_response,
)


def _nl(**kwargs):
    base = {
        "rule_id": "r1",
        "name": "标题栏必有",
        "rule_category": "natural_language",
        "review_area": "title_block",
        "target_area_or_class": "title_block",
        "text_audit_grain": "area",
        "property": "",
        "audit_prompt": "每张图纸都有标题栏",
        "drawing_formats": ["PDF"],
        "package_id": "pkg_a",
        "enabled": True,
    }
    base.update(kwargs)
    return base


def test_duplicate_name():
    existing = [
        _nl(
            rule_id="a",
            name="测试规则",
            review_area="bom",
            target_area_or_class="bom",
            audit_prompt="A",
            package_id="pkg_a",
        )
    ]
    out = check_nl_rule_overlap(
        _nl(
            name=" 测试规则 ",
            review_area="title_block",
            target_area_or_class="title_block",
            audit_prompt="完全不同的正文",
            package_id="pkg_a",
        ),
        existing,
        semantic_enabled=False,
    )
    assert out["has_duplicates"]
    assert any(x["kind"] == "duplicate_name" for x in out["duplicates"])
    assert not out["has_conflicts"]


def test_duplicate_prompt_same_scope():
    existing = [_nl(rule_id="a", audit_prompt="每张图纸都有标题栏", package_id="pkg_a")]
    out = check_nl_rule_overlap(
        _nl(name="另一名称", audit_prompt="每张图纸都有标题栏", package_id="pkg_a"),
        existing,
        semantic_enabled=False,
    )
    assert out["has_duplicates"]
    assert any(x["kind"] == "duplicate_prompt" for x in out["duplicates"])
    assert not out["has_conflicts"]


def test_scope_overlap_conflict_different_prompt_when_semantic_off():
    existing = [_nl(rule_id="a", name="旧规则", audit_prompt="必须有标题栏", package_id="pkg_a")]
    out = check_nl_rule_overlap(
        _nl(name="新规则", audit_prompt="标题栏图号不能为空", package_id="pkg_a"),
        existing,
        semantic_enabled=False,
    )
    assert out["has_conflicts"]
    assert any(x["kind"] == "scope_overlap" for x in out["conflicts"])
    assert not out["has_duplicates"]


def test_exclude_self_on_edit():
    existing = [_nl(rule_id="self", name="我自己", audit_prompt="正文X", package_id="pkg_a")]
    out = check_nl_rule_overlap(
        _nl(rule_id="self", name="我自己", audit_prompt="正文X", package_id="pkg_a"),
        existing,
        exclude_rule_id="self",
        semantic_enabled=False,
    )
    assert not out["has_duplicates"]
    assert not out["has_conflicts"]


def test_formats_no_overlap_skips():
    existing = [_nl(rule_id="a", drawing_formats=["DWG"], audit_prompt="同正文", package_id="pkg_a")]
    out = check_nl_rule_overlap(
        _nl(name="x", drawing_formats=["PDF"], audit_prompt="同正文", package_id="pkg_a"),
        existing,
        semantic_enabled=False,
    )
    assert not out["has_duplicates"]
    assert not out["has_conflicts"]


def test_cross_package_not_compared():
    """跨规则包：即使同名同正文也不提示。"""
    existing = [_nl(rule_id="a", name="同名", audit_prompt="同正文", package_id="pkg_a")]
    out = check_nl_rule_overlap(
        _nl(name="同名", audit_prompt="同正文", package_id="pkg_b"),
        existing,
        semantic_enabled=False,
    )
    assert not out["has_duplicates"]
    assert not out["has_conflicts"]


def test_all_rules_package_detects_within_all_rules_only():
    """「全部规则」也做检测，但只比 package_id=all_rules 的规则。"""
    existing = [
        _nl(rule_id="a", name="同名", audit_prompt="同正文", package_id="all_rules"),
        _nl(
            rule_id="b",
            name="同名",
            audit_prompt="同正文",
            package_id="pkg_other",
        ),
    ]
    out = check_nl_rule_overlap(
        _nl(name="同名", audit_prompt="同正文", package_id="all_rules"),
        existing,
        semantic_enabled=False,
    )
    assert out.get("skipped") is not True
    assert out["has_duplicates"]
    ids = {x["rule_id"] for x in out["duplicates"]}
    assert "a" in ids
    assert "b" not in ids


def test_all_rules_package_can_still_skip_when_flag_on():
    existing = [_nl(rule_id="a", name="同名", audit_prompt="同正文", package_id="all_rules")]
    out = check_nl_rule_overlap(
        _nl(name="同名", audit_prompt="同正文", package_id="all_rules"),
        existing,
        semantic_enabled=False,
        skip_all_rules_package=True,
    )
    assert out.get("skipped") is True
    assert not out["has_duplicates"]


def test_disabled_rules_included_and_labeled():
    """未启用规则也参与检测，命中需带 enabled=False / enabled_label=未启用。"""
    existing = [
        _nl(
            rule_id="off1",
            name="关闭同名",
            audit_prompt="关闭规则正文",
            package_id="pkg_a",
            enabled=False,
        )
    ]
    out = check_nl_rule_overlap(
        _nl(name="关闭同名", audit_prompt="关闭规则正文", package_id="pkg_a"),
        existing,
        semantic_enabled=False,
        enabled_only=False,
    )
    assert out["has_duplicates"]
    hit = next(x for x in out["duplicates"] if x["rule_id"] == "off1")
    assert hit["enabled"] is False
    assert hit["enabled_label"] == "未启用"
    assert "未启用" in hit["reason"]


def test_title_item_property_scopes_differ():
    existing = [
        _nl(
            rule_id="a",
            text_audit_grain="item",
            property="图号",
            audit_prompt="图号必填",
            package_id="pkg_a",
        )
    ]
    out = check_nl_rule_overlap(
        _nl(
            name="比例规则",
            text_audit_grain="item",
            property="比例",
            audit_prompt="比例必填",
            package_id="pkg_a",
        ),
        existing,
        semantic_enabled=False,
    )
    assert not out["has_conflicts"]
    assert not out["has_duplicates"]


def test_normalize_name_casefold():
    assert normalize_rule_name("  Ab C  ") == normalize_rule_name("ab c")


def test_literal_same_short_circuits_llm():
    """字面全等直接 duplicate_prompt，不调用 chat_json。"""
    calls = {"n": 0}

    def boom(*_a, **_k):
        calls["n"] += 1
        raise AssertionError("不应调用 LLM")

    existing = [_nl(rule_id="a", audit_prompt="必须大写", package_id="pkg_a")]
    out = check_nl_rule_overlap(
        _nl(name="新", audit_prompt="必须大写", package_id="pkg_a"),
        existing,
        semantic_enabled=True,
        chat_json_fn=boom,
    )
    assert calls["n"] == 0
    assert any(x["kind"] == "duplicate_prompt" for x in out["duplicates"])
    assert out["semantic"]["peer_count"] == 0


def test_semantic_complement_not_reported():
    def fake_chat(_sys, _user, **_kw):
        return {
            "items": [
                {
                    "rule_id": "a",
                    "relation": "complement",
                    "confidence": 0.95,
                    "reason_zh": "存在性 vs 字段规则",
                }
            ]
        }

    existing = [_nl(rule_id="a", name="有明细栏", audit_prompt="每张图必须有明细栏", package_id="pkg_a")]
    out = check_nl_rule_overlap(
        _nl(name="重量", audit_prompt="明细栏单件重量小数位=1", package_id="pkg_a"),
        existing,
        semantic_enabled=True,
        chat_json_fn=fake_chat,
        semantic_settings={"batch_size": 8, "confidence_min": 0.75},
    )
    assert not out["has_duplicates"]
    assert not out["has_conflicts"]
    assert out["semantic"]["ran"] is True


def test_semantic_same_and_conflict_mapping():
    def fake_chat(_sys, _user, **_kw):
        return {
            "items": [
                {
                    "rule_id": "same1",
                    "relation": "same",
                    "confidence": 0.9,
                    "reason_zh": "等价表述",
                },
                {
                    "rule_id": "conf1",
                    "relation": "conflict",
                    "confidence": 0.88,
                    "reason_zh": "小数位互斥",
                },
                {
                    "rule_id": "ov1",
                    "relation": "overlap",
                    "confidence": 0.8,
                    "reason_zh": "部分重叠",
                },
            ]
        }

    existing = [
        _nl(rule_id="same1", name="大写", audit_prompt="字符串必须大写", package_id="pkg_a"),
        _nl(rule_id="conf1", name="两位", audit_prompt="小数位必须=2", package_id="pkg_a"),
        _nl(rule_id="ov1", name="重量列", audit_prompt="须有重量列", package_id="pkg_a"),
    ]
    out = check_nl_rule_overlap(
        _nl(name="新", audit_prompt="字母都不能小写；小数位=1；有单件重量列", package_id="pkg_a"),
        existing,
        semantic_enabled=True,
        chat_json_fn=fake_chat,
        semantic_settings={"batch_size": 10, "confidence_min": 0.75},
    )
    kinds_dup = {x["kind"] for x in out["duplicates"]}
    kinds_conf = {x["kind"] for x in out["conflicts"]}
    assert "semantic_duplicate" in kinds_dup
    assert "semantic_overlap" in kinds_dup
    assert "semantic_conflict" in kinds_conf
    assert not any(x["kind"] == "scope_overlap" for x in out["conflicts"])


def test_semantic_batch_aggregate():
    """分批调用后汇总；batch_size=1 时应调用 2 次。"""
    calls = []

    def fake_chat(_sys, user, **_kw):
        calls.append(user)
        # 从 user JSON 里不好解析，按调用次序返回
        if len(calls) == 1:
            return {
                "items": [
                    {"rule_id": "p1", "relation": "same", "confidence": 0.91, "reason_zh": "批1"}
                ]
            }
        return {
            "items": [
                {"rule_id": "p2", "relation": "conflict", "confidence": 0.9, "reason_zh": "批2"}
            ]
        }

    existing = [
        _nl(rule_id="p1", name="A", audit_prompt="规则正文甲", package_id="pkg_a"),
        _nl(rule_id="p2", name="B", audit_prompt="规则正文乙", package_id="pkg_a"),
    ]
    out = check_nl_rule_overlap(
        _nl(name="新", audit_prompt="新候选正文", package_id="pkg_a"),
        existing,
        semantic_enabled=True,
        chat_json_fn=fake_chat,
        semantic_settings={"batch_size": 1, "confidence_min": 0.7},
    )
    assert len(calls) == 2
    assert out["semantic"]["batches"] == 2
    assert out["has_duplicates"]
    assert out["has_conflicts"]


def test_parse_semantic_response_fills_missing():
    parsed = parse_semantic_response(
        {"items": [{"rule_id": "a", "relation": "same", "confidence": 0.9, "reason_zh": "x"}]},
        peer_ids=["a", "b"],
    )
    assert len(parsed) == 2
    assert parsed[0]["relation"] == "same"
    assert parsed[1]["relation"] == "unrelated"


def test_filter_reportable_relations_threshold():
    items = [
        {"rule_id": "1", "relation": "same", "confidence": 0.9},
        {"rule_id": "2", "relation": "conflict", "confidence": 0.5},
        {"rule_id": "3", "relation": "complement", "confidence": 0.99},
    ]
    out = filter_reportable_relations(items, confidence_min=0.75)
    assert len(out) == 1
    assert out[0]["rule_id"] == "1"


def _structured(**kwargs):
    """最小结构化规则：一条 condition + natural_language。"""
    base = {
        "rule_id": "s1",
        "name": "结构化样例",
        "rule_category": "structured",
        "review_area": "title_block",
        "text_audit_grain": "area",
        "property": "",
        "drawing_formats": ["PDF"],
        "package_id": "pkg_a",
        "enabled": True,
        "conditions": [
            {
                "schema_version": 1,
                "property": "重量",
                "natural_language": "（标题栏）中的（重量），（小数点位数）等于（4）",
            }
        ],
    }
    base.update(kwargs)
    return base


def test_extract_comparable_prompt_structured():
    from drawing_review_service.rules.nl_overlap import extract_comparable_prompt

    s = _structured()
    assert "重量" in extract_comparable_prompt(s)
    assert extract_comparable_prompt(_nl(audit_prompt="  ABC  ")) == "ABC"


def test_structured_vs_structured_literal_same():
    """结构化↔结构化：同 scope 且 natural_language 字面相同 → duplicate_prompt。"""
    existing = [
        _structured(
            rule_id="old",
            name="旧重量规则",
            conditions=[
                {
                    "property": "重量",
                    "natural_language": "（标题栏）中的（重量），（小数点位数）等于（4）",
                }
            ],
        )
    ]
    out = check_nl_rule_overlap(
        _structured(
            name="新重量规则",
            conditions=[
                {
                    "property": "重量",
                    "natural_language": "（标题栏）中的（重量），（小数点位数）等于（4）",
                }
            ],
        ),
        existing,
        semantic_enabled=False,
    )
    assert out["has_duplicates"]
    assert any(x["kind"] == "duplicate_prompt" for x in out["duplicates"])
    assert any(x.get("rule_category") == "structured" for x in out["duplicates"])


def test_nl_vs_structured_literal_same():
    """NL↔结构化：可比对正文相同 → 字面重复。"""
    nl_text = "（标题栏）中的（重量），（小数点位数）等于（4）"
    existing = [
        _structured(
            rule_id="st",
            name="结构化重量",
            conditions=[{"property": "重量", "natural_language": nl_text}],
        )
    ]
    out = check_nl_rule_overlap(
        _nl(
            name="NL重量",
            text_audit_grain="item",
            property="重量",
            audit_prompt=nl_text,
            package_id="pkg_a",
        ),
        existing,
        semantic_enabled=False,
    )
    assert out["has_duplicates"]
    assert any(x["kind"] == "duplicate_prompt" for x in out["duplicates"])


def test_structured_drawing_scope_and_semantic_conflict():
    """绘图区同目标同子类型：不同正文走语义 conflict。"""

    def fake_chat(_sys, _user, **_kw):
        return {
            "items": [
                {
                    "rule_id": "st1",
                    "relation": "conflict",
                    "confidence": 0.9,
                    "reason_zh": "小数位要求互斥",
                }
            ]
        }

    existing = [
        _structured(
            rule_id="st1",
            name="非对称小数位一致",
            review_area="drawing_area",
            conditions=[
                {
                    "area": "drawing_area",
                    "dimensionType": "dimension_tolerance",
                    "annotationType": {"value": "asymmetric_tolerance", "label_zh": "非对称公差"},
                    "natural_language": "上偏差和下偏差小数位数必须一致",
                }
            ],
        )
    ]
    out = check_nl_rule_overlap(
        _nl(
            name="NL小数位",
            review_area="drawing_area",
            target_area_or_class="dimension_tolerance",
            rule_type="KNOWN_ANNOTATION",
            annotation_type={"value": "asymmetric_tolerance"},
            audit_prompt="上偏差与下偏差的小数位数允许不同",
            package_id="pkg_a",
        ),
        existing,
        semantic_enabled=True,
        chat_json_fn=fake_chat,
        semantic_settings={"batch_size": 8, "confidence_min": 0.75},
    )
    assert out["has_conflicts"]
    assert any(x["kind"] == "semantic_conflict" for x in out["conflicts"])


def test_drawing_soft_scope_when_anno_missing_on_nl():
    """NL 未选子类型时，仍可与同目标、带 annotation 的结构化比对。"""
    from drawing_review_service.rules.nl_overlap import nl_scope_key, scopes_compatible

    nl = _nl(
        review_area="drawing_area",
        target_area_or_class="dimension_tolerance",
        rule_type="KNOWN_ANNOTATION",
        annotation_type=None,
        audit_prompt="x",
    )
    st = _structured(
        review_area="drawing_area",
        conditions=[
            {
                "dimensionType": "dimension_tolerance",
                "annotationType": {"value": "asymmetric_tolerance"},
                "natural_language": "y",
            }
        ],
    )
    assert scopes_compatible(nl_scope_key(nl), nl_scope_key(st))


def test_different_annotation_subtypes_not_compared():
    """两侧都有且不同的 annotation 子类型 → 不进入正文比对。"""
    existing = [
        _structured(
            rule_id="sym",
            name="对称",
            review_area="drawing_area",
            conditions=[
                {
                    "dimensionType": "dimension_tolerance",
                    "annotationType": {"value": "symmetric_tolerance"},
                    "natural_language": "对称公差小数位规则",
                }
            ],
        )
    ]
    out = check_nl_rule_overlap(
        _structured(
            name="非对称",
            review_area="drawing_area",
            conditions=[
                {
                    "dimensionType": "dimension_tolerance",
                    "annotationType": {"value": "asymmetric_tolerance"},
                    "natural_language": "非对称公差小数位规则",
                }
            ],
        ),
        existing,
        semantic_enabled=False,
    )
    assert not out["has_duplicates"]
    assert not out["has_conflicts"]


def test_title_item_all_vs_item_property_soft_scope():
    """例2：NL 审核粒度 item + property=__all__ 应与结构化 item/重量 可比。"""
    from drawing_review_service.rules.nl_overlap import nl_scope_key, scopes_compatible

    nl = _nl(
        name="标题栏填写判定",
        text_audit_grain="item",
        property="__all__",
        audit_prompt="标题栏重量的小数点的位数必须等于4",
        package_id="pkg_a",
    )
    st = _structured(
        rule_id="st_weight",
        name="结构化重量小数位",
        conditions=[
            {
                "property": "重量",
                "natural_language": "（标题栏）中的（重量），（小数点位数）等于（4）",
            }
        ],
    )
    assert scopes_compatible(nl_scope_key(nl), nl_scope_key(st))

    out = check_nl_rule_overlap(nl, [st], semantic_enabled=False)
    # 正文不完全相同 → 语义关时至少弱冲突；关键是不能因 scope 直接跳过
    assert out["has_conflicts"]
    assert any(x["kind"] == "scope_overlap" for x in out["conflicts"])
    assert any(x.get("rule_id") == "st_weight" for x in out["conflicts"])


def test_title_block_area_nl_vs_item_structured_soft_scope():
    """图1：NL 整区标题栏 vs 结构化重量字段 —— 作用域软匹配后应能比上。"""
    nl_text = "标题栏重量的小数点位数必须等于4"
    st_text = "（标题栏）中的（重量），（小数点位数）等于（4）"
    existing = [
        _structured(
            rule_id="st1",
            name="结构化重量",
            conditions=[{"property": "重量", "natural_language": st_text}],
        )
    ]
    out = check_nl_rule_overlap(
        _nl(
            name="NL重量",
            text_audit_grain="area",
            property="",
            audit_prompt=nl_text,
            package_id="pkg_a",
        ),
        existing,
        semantic_enabled=False,
    )
    # 正文不完全相同 → 语义关时至少弱冲突
    assert out["has_conflicts"]
    assert any(x["kind"] == "scope_overlap" for x in out["conflicts"])


def test_semantic_llm_failure_falls_back_to_scope_overlap():
    """图2场景：语义 LLM 失败时回退弱冲突，不可静默放行。"""

    def boom(*_a, **_k):
        raise RuntimeError("LLM 请求失败 HTTP 401: 无效的令牌")

    existing = [
        _structured(
            rule_id="d1",
            name="冲突1",
            review_area="drawing_area",
            conditions=[
                {
                    "dimensionType": "dimension_tolerance",
                    "annotationType": {"value": "asymmetric_tolerance"},
                    "natural_language": "上偏差小于下偏差的100%",
                }
            ],
        )
    ]
    out = check_nl_rule_overlap(
        _structured(
            name="冲突2",
            review_area="drawing_area",
            conditions=[
                {
                    "dimensionType": "dimension_tolerance",
                    "annotationType": {"value": "asymmetric_tolerance"},
                    "natural_language": "上偏差小于下偏差的80%",
                }
            ],
        ),
        existing,
        semantic_enabled=True,
        chat_json_fn=boom,
        semantic_settings={"batch_size": 8, "confidence_min": 0.75},
    )
    assert out["semantic"]["errors"]
    assert out["has_conflicts"]
    assert any(x["kind"] == "scope_overlap" and x.get("llm_failed") for x in out["conflicts"])
