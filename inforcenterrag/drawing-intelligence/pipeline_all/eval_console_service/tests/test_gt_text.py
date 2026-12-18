"""gt_text：打标宇宙与文本应审计划。"""

from __future__ import annotations

from eval_console_service.gt_text import (
    apply_table_tag_items,
    build_expected_text_audit_plan,
    build_table_tag_editor_rows,
    normalize_table_tags,
)


def test_normalize_table_tags_fine():
    assert normalize_table_tags(["title_block", "bom", "other"]) == ["title_block", "bom"]
    assert normalize_table_tags(["other"]) == ["other"]
    assert normalize_table_tags(["标题栏", "变更栏"]) == ["title_block", "revisions"]
    assert normalize_table_tags(["bom", "bom_body_only"]) == ["bom"]
    assert normalize_table_tags(["明细续列"]) == ["bom_body_only"]
    assert normalize_table_tags(["revisions", "revisions_header_only"]) == ["revisions"]
    assert normalize_table_tags(["revisions_header_only"]) == ["revisions"]
    assert normalize_table_tags(["变更仅表头"]) == ["revisions"]
    assert normalize_table_tags(["technical_requirements"]) == ["technical_requirements"]
    assert normalize_table_tags(["技术要求"]) == ["technical_requirements"]


def test_score_table_tags_prefill_perfect():
    from eval_console_service.gt_text import score_table_tags_from_editor_rows

    rows = [
        {
            "needs_tag": True,
            "gt_crop_id": "gta_0000",
            "tags": ["title_block", "revisions"],
            "prefill_tags": ["title_block", "revisions"],
        },
        {
            "fixed_tag": True,
            "gt_crop_id": "gta_0001",
            "tags": ["technical_requirements"],
            "prefill_tags": ["technical_requirements"],
        },
    ]
    s = score_table_tags_from_editor_rows(rows, gt_source="prefill_pred")
    assert s["unit"] == "instance"
    assert s["exact_crop_n"] == 2
    assert s["miss_crop_n"] == 0 and s["wrong_crop_n"] == 0
    assert s["instance_accuracy"] == 1.0


def test_score_table_tags_none_correct_vs_partial():
    """未全对互斥二分：完全没选对 / 少选或多选。"""
    from eval_console_service.gt_text import score_table_tags_from_editor_rows

    rows = [
        {
            "gt_crop_id": "a",
            "needs_tag": True,
            "tags": ["title_block", "bom"],
            "prefill_tags": ["revisions"],  # 无交集 → 完全没选对
        },
        {
            "gt_crop_id": "b",
            "needs_tag": True,
            "tags": ["title_block", "bom"],
            "prefill_tags": ["title_block"],  # 有交集但不全 → 少选或多选
        },
        {
            "gt_crop_id": "c",
            "needs_tag": True,
            "tags": ["title_block"],
            "prefill_tags": ["title_block"],  # 全对
        },
    ]
    s = score_table_tags_from_editor_rows(rows, gt_source="saved")
    assert s["scored_crop_n"] == 3
    assert s["exact_crop_n"] == 1
    assert s["none_correct_n"] == 1
    assert s["partial_n"] == 1
    assert abs((s["exact_crop_n"] + s["none_correct_n"] + s["partial_n"]) - s["scored_crop_n"]) < 1e-9


def test_score_table_tags_bom_vs_body_only_is_wrong_not_miss():
    """明细栏 ↔ 明细续列：同粗类细标替换，只计推理错标、不计漏标。"""
    from eval_console_service.gt_text import score_table_tags_from_editor_rows

    rows = [
        {
            "gt_crop_id": "gta_0002",
            "region_type": "table",
            "needs_tag": True,
            "tags": ["bom_body_only"],
            "prefill_tags": ["bom"],
        },
        {
            "gt_crop_id": "gta_0005",
            "fixed_tag": True,
            "tags": ["technical_requirements"],
            "prefill_tags": ["technical_requirements"],
        },
    ]
    s = score_table_tags_from_editor_rows(rows, gt_source="saved")
    assert s["miss_crop_n"] == 0
    assert s["wrong_crop_n"] == 1
    assert s["exact_crop_n"] == 1
    assert abs(s["miss_rate"] or 0) < 1e-9
    assert abs(s["wrong_rate"] - 0.5) < 1e-9


def test_score_table_tags_legacy_header_only_maps_exact():
    """旧 GT revisions_header_only 与推理 revisions 读时均归一为 revisions → 全对。"""
    from eval_console_service.gt_text import score_table_tags_from_editor_rows

    rows = [
        {
            "gt_crop_id": "gta_0000",
            "region_type": "table",
            "needs_tag": True,
            "tags": ["title_block", "bom", "revisions_header_only"],
            "prefill_tags": ["title_block", "bom", "revisions"],
        },
        {
            "gt_crop_id": "gta_0001",
            "region_type": "note",
            "fixed_tag": True,
            "tags": ["technical_requirements"],
            "prefill_tags": ["technical_requirements"],
        },
    ]
    s = score_table_tags_from_editor_rows(rows, gt_source="saved")
    assert s["unit"] == "instance"
    assert s["scored_crop_n"] == 2
    assert s["exact_crop_n"] == 2
    assert s["miss_crop_n"] == 0
    assert s["wrong_crop_n"] == 0
    assert abs(s["instance_accuracy"] - 1.0) < 1e-9


def test_score_table_tags_instance_miss_and_wrong_coarse():
    from eval_console_service.gt_text import score_table_tags_from_editor_rows

    rows = [
        {
            "needs_tag": True,
            "gt_crop_id": "gta_0000",
            "region_type": "table",
            "tags": ["title_block", "bom"],
            "prefill_tags": ["title_block", "revisions"],
        }
    ]
    s = score_table_tags_from_editor_rows(rows)
    assert s["miss_crop_n"] == 1
    assert s["wrong_crop_n"] == 1


def test_score_gt_e_tech_soft_whitespace_and_case():
    """技术要求：空白/大小写/标点/× 差异仍算 TP，不成对多检漏检。"""
    from eval_console_service.gt_text import score_gt_e_areas

    pred = {
        "title_block": [],
        "bom": [],
        "revisions": [],
        "technical_requirements": [
            {"text": "调质处理 HB215-255"},
            {"text": "油压试验63kg/cm²，压力不得渗油"},
            {"text": "倒角1×45°"},
        ],
    }
    gt = {
        "title_block": [],
        "bom": [],
        "revisions": [],
        "technical_requirements": [
            {"text": "调质处理HB215-255"},
            {"text": "油压试验63Kg/cm²压力不得渗油"},
            {"text": "倒角1x45°"},
        ],
    }
    s = score_gt_e_areas(gt, pred)
    t = s["by_area"]["technical_requirements"]
    assert t["tp"] == 3
    assert t["fp"] == 0 and t["fn"] == 0
    assert not t["over_detected"] and not t["under_detected"]


def test_score_gt_e_tech_dash_and_diameter_soft_match():
    """破折号 —/－ 与半角 -、直径 Ø/φ 差异仍算 TP。"""
    from eval_console_service.gt_text import score_gt_e_areas

    pred = {
        "title_block": [],
        "bom": [],
        "revisions": [],
        "technical_requirements": [
            {"text": "4.线性尺寸的未注公差按GB/T 1804-m；"},
            {"text": "加工Ø120内孔"},
        ],
    }
    gt = {
        "title_block": [],
        "bom": [],
        "revisions": [],
        "technical_requirements": [
            {"text": "4. 线性尺寸的未注公差按GB/T 1804—m；"},
            {"text": "加工φ120内孔"},
        ],
    }
    s = score_gt_e_areas(gt, pred)
    t = s["by_area"]["technical_requirements"]
    assert t["tp"] == 2
    assert t["fp"] == 0 and t["fn"] == 0


def test_score_gt_e_tech_pred_split_matches_gt_line():
    """推理拆两行、真值写一行：拼接软键相等 → 1 TP，不记多检漏检。"""
    from eval_console_service.gt_text import score_gt_e_areas

    pred = {
        "title_block": [],
        "bom": [],
        "revisions": [],
        "technical_requirements": [
            {"text": "2. 未注尺寸公差按GB/T1804-m;"},
            {"text": "未注形位公差按GB/T1184-K;"},
        ],
    }
    gt = {
        "title_block": [],
        "bom": [],
        "revisions": [],
        "technical_requirements": [
            {"text": "2.未注尺寸公差按GB/T1804-m;未注形位公差按GB/T1184-K;"},
        ],
    }
    s = score_gt_e_areas(gt, pred)
    t = s["by_area"]["technical_requirements"]
    assert t["tp"] == 1
    assert t["fp"] == 0 and t["fn"] == 0
    assert all(v.get("verdict") == "tp" for v in (t.get("pred_verdicts") or []))
    assert all(v.get("verdict") == "tp" for v in (t.get("gt_verdicts") or []))

    pred = {
        "title_block": [{"label": "重量", "value": "0.4"}, {"label": "比例", "value": "1:1"}],
        "bom": [{"序号": "1", "名称": "吊杆"}],
        "revisions": [],
        "technical_requirements": [{"text": "1. 倒角"}],
    }
    gt = {
        "title_block": [{"label": "重量", "value": "0.4"}, {"label": "比例", "value": "1:2"}],
        "bom": [{"序号": "1", "名称": "吊杆"}],
        "revisions": [],
        "technical_requirements": [{"text": "1. 倒角"}],
    }
    s1 = score_gt_e_areas(gt, pred)
    t = s1["by_area"]["title_block"]
    assert t["tp"] == 1
    assert t["wrong_detected"]
    assert any("比例" in x for x in t["wrong_detected"])
    # 同键不同值 → 错检列表单独；P/R 按类错计 FP+FN
    assert t["fp"] == 1 and t["fn"] == 1
    assert t.get("wrong_n") == 1
    assert t.get("fp_over", 0) == 0 and t.get("fn_under", 0) == 0
    assert not t["over_detected"] and not t["under_detected"]
    blob = " ".join(s1.get("over_detected") or []) + " ".join(s1.get("under_detected") or [])
    assert "\u0001" not in blob


def test_score_gt_e_title_soft_label_paren_is_wrong():
    """图1：质量(Kg vs 质量(Kg) —— 键单侧软对上、值相同 → 错检。"""
    from eval_console_service.gt_text import score_gt_e_areas

    pred = {"title_block": [{"label": "质量(Kg", "value": "2236"}], "bom": [], "revisions": [], "technical_requirements": []}
    gt = {"title_block": [{"label": "质量(Kg)", "value": "2236"}], "bom": [], "revisions": [], "technical_requirements": []}
    s = score_gt_e_areas(gt, pred)
    t = s["by_area"]["title_block"]
    assert t["tp"] == 0
    assert t["fp"] == 1 and t["fn"] == 1
    assert t.get("wrong_n") == 1
    assert t["wrong_detected"]
    assert not t["over_detected"] and not t["under_detected"]


def test_score_gt_e_title_chinese_whitespace_ignored():
    """纯中文键/值忽略空格：「重 量」≡「重量」；「第 张」≡「第张」。"""
    from eval_console_service.gt_text import score_gt_e_areas

    pred = {
        "title_block": [
            {"label": "重 量", "value": None},
            {"label": "第  张", "value": "1"},
            {"label": "共张", "value": "1"},
            {"label": "比例", "value": "1:2"},
        ],
        "bom": [],
        "revisions": [],
        "technical_requirements": [],
    }
    gt = {
        "title_block": [
            {"label": "重量", "value": None},
            {"label": "第张", "value": "1"},
            {"label": "共 张", "value": "1"},
            {"label": "比例", "value": "1:2"},
        ],
        "bom": [],
        "revisions": [],
        "technical_requirements": [],
    }
    s = score_gt_e_areas(gt, pred)
    t = s["by_area"]["title_block"]
    assert t["tp"] == 4
    assert t["fp"] == 0 and t["fn"] == 0
    assert not t.get("wrong_detected")
    assert not t["over_detected"] and not t["under_detected"]


def test_score_gt_e_bom_half_plus_columns_is_wrong():
    """列序值一致 >50%（3 列里对 2 列）→ 错检列表；P/R 计 FP+FN。"""
    from eval_console_service.gt_text import score_gt_e_areas

    pred = {
        "title_block": [],
        "bom": [{"序号": "1", "名称": "吊杆A", "数量": "2"}],
        "revisions": [],
        "technical_requirements": [],
    }
    gt = {
        "title_block": [],
        "bom": [{"序号": "1", "名称": "吊杆B", "数量": "2"}],
        "revisions": [],
        "technical_requirements": [],
    }
    s = score_gt_e_areas(gt, pred)
    b = s["by_area"]["bom"]
    assert b["tp"] == 0
    assert b["fp"] == 1 and b["fn"] == 1
    assert b.get("wrong_n") == 1
    assert b["wrong_detected"]
    assert not b["over_detected"] and not b["under_detected"]
    # 格子级：2 格对、1 格错 → 不全盘否定
    cell = b.get("cell") or {}
    assert cell.get("tp") == 2
    assert cell.get("fp") == 1 and cell.get("fn") == 1
    assert s.get("cell", {}).get("tp") == 2


def test_score_gt_e_title_cell_keeps_correct_slot():
    """标题栏 label 对、value 错：行级错检；格子级 label 仍计 TP。"""
    from eval_console_service.gt_text import score_gt_e_areas

    pred = {
        "title_block": [{"label": "图号", "value": "ABC-1"}],
        "bom": [],
        "revisions": [],
        "technical_requirements": [],
        "additional_block": [],
    }
    gt = {
        "title_block": [{"label": "图号", "value": "ABC-2"}],
        "bom": [],
        "revisions": [],
        "technical_requirements": [],
        "additional_block": [],
    }
    s = score_gt_e_areas(gt, pred)
    t = s["by_area"]["title_block"]
    assert t["tp"] == 0 and t.get("wrong_n") == 1
    cell = t.get("cell") or {}
    assert cell.get("tp") == 1  # label
    assert cell.get("fp") == 1 and cell.get("fn") == 1  # value

def test_score_gt_e_bom_soft_empty_and_multiply_sign():
    """空材料列 / ×·x 差异不应再判错检。"""
    from eval_console_service.gt_text import score_gt_e_areas

    pred = {
        "title_block": [],
        "bom": [{"序号": "6", "代号": "GB/T70.1-2000", "名称": "内六角螺钉M5×12", "数量": "3"}],
        "revisions": [],
        "technical_requirements": [],
    }
    gt = {
        "title_block": [],
        "bom": [
            {
                "序号": "6",
                "代号": "GB/T70.1-2000",
                "名称": "内六角螺钉M5x12",
                "数量": "3",
                "材料": None,
            }
        ],
        "revisions": [],
        "technical_requirements": [],
    }
    s = score_gt_e_areas(gt, pred)
    b = s["by_area"]["bom"]
    assert b["tp"] == 1
    assert b["fp"] == 0 and b["fn"] == 0
    assert not b.get("wrong_detected")


def test_score_gt_e_tech_roughness_soft_match():
    from eval_console_service.gt_text import score_gt_e_areas

    pred = {
        "title_block": [],
        "bom": [],
        "revisions": [],
        "technical_requirements": [{"text": "其余√"}, {"text": "6.3"}],
    }
    gt = {
        "title_block": [],
        "bom": [],
        "revisions": [],
        "technical_requirements": [{"text": "其余6.3"}],
    }
    s = score_gt_e_areas(gt, pred)
    t = s["by_area"]["technical_requirements"]
    # 软键拼接：其余 + 6.3 ≡ 其余6.3
    assert t["tp"] == 1
    assert t["fp"] == 0 and t["fn"] == 0


def test_score_gt_e_tech_ra_is_strict_string():
    """其余Ra12.5 与 其余12.5 按字符串不对齐（Ra 不能软抹掉）。"""
    from eval_console_service.gt_text import score_gt_e_areas

    pred = {
        "title_block": [],
        "bom": [],
        "revisions": [],
        "technical_requirements": [{"text": "其余12.5"}],
    }
    gt = {
        "title_block": [],
        "bom": [],
        "revisions": [],
        "technical_requirements": [{"text": "其余Ra12.5"}],
    }
    s = score_gt_e_areas(gt, pred)
    t = s["by_area"]["technical_requirements"]
    assert t["tp"] == 0
    assert t["fp"] == 1 and t["fn"] == 1


def test_score_gt_e_bom_half_or_less_is_over_under():
    """共用列一致 ≤50%（3 列只对 1 列）→ 多检+漏检，不算错检。"""
    from eval_console_service.gt_text import score_gt_e_areas

    pred = {
        "title_block": [],
        "bom": [{"序号": "1", "名称": "吊杆A", "数量": "9"}],
        "revisions": [],
        "technical_requirements": [],
    }
    gt = {
        "title_block": [],
        "bom": [{"序号": "1", "名称": "吊杆B", "数量": "2"}],
        "revisions": [],
        "technical_requirements": [],
    }
    s = score_gt_e_areas(gt, pred)
    b = s["by_area"]["bom"]
    assert b.get("wrong_n", 0) == 0
    assert b["fp"] == 1 and b["fn"] == 1
    assert b["over_detected"] and b["under_detected"]


def test_score_gt_e_revisions_header_only_match():
    """仅表头且列名一致 → header TP；内容行指标为空。"""
    from eval_console_service.gt_text import score_gt_e_areas

    rows = [{"_header_only": True, "_headers": ["标记", "处数", "更改文件号"]}]
    pred = {"title_block": [], "bom": [], "revisions": rows, "technical_requirements": []}
    gt = {"title_block": [], "bom": [], "revisions": list(rows), "technical_requirements": []}
    s = score_gt_e_areas(gt, pred)
    rev = s["by_area"]["revisions"]
    assert rev["tp"] == 0 and rev["fp"] == 0 and rev["fn"] == 0
    h = rev["header"]
    assert h["tp"] == 3 and h["fp"] == 0 and h["fn"] == 0
    assert s["header"]["tp"] == 3


def test_score_gt_e_revisions_header_mismatch():
    """仅表头列名差一字 → header FP+FN。"""
    from eval_console_service.gt_text import score_gt_e_areas

    pred = {
        "title_block": [],
        "bom": [],
        "revisions": [{"_header_only": True, "_headers": ["标记", "处数", "更改文件号X"]}],
        "technical_requirements": [],
    }
    gt = {
        "title_block": [],
        "bom": [],
        "revisions": [{"_header_only": True, "_headers": ["标记", "处数", "更改文件号"]}],
        "technical_requirements": [],
    }
    s = score_gt_e_areas(gt, pred)
    h = s["by_area"]["revisions"]["header"]
    assert h["tp"] == 2
    assert h["fp"] == 1 and h["fn"] == 1


def test_score_gt_e_revisions_header_and_rows_independent():
    """有内容行时 header 与 row 指标互不吞掉。"""
    from eval_console_service.gt_text import score_gt_e_areas

    pred = {
        "title_block": [],
        "bom": [],
        "revisions": [
            {"_header_only": True, "_headers": ["标记", "处数"]},
            {"标记": "A", "处数": "1"},
        ],
        "technical_requirements": [],
    }
    gt = {
        "title_block": [],
        "bom": [],
        "revisions": [
            {"_header_only": True, "_headers": ["标记", "处数"]},
            {"标记": "A", "处数": "1"},
        ],
        "technical_requirements": [],
    }
    s = score_gt_e_areas(gt, pred)
    rev = s["by_area"]["revisions"]
    assert rev["tp"] == 1 and rev["fp"] == 0 and rev["fn"] == 0
    assert rev["header"]["tp"] == 2


def test_score_gt_e_bom_header_vs_content_split():
    """列名不同、值同序相同 → 正文 TP；表头单独扣分；表头不计入整图 micro。"""
    from eval_console_service.gt_text import score_gt_e_areas

    pred = {
        "title_block": [],
        "bom": [{"序号": "1", "名称": "吊杆", "单重": "2.5"}],
        "revisions": [],
        "technical_requirements": [],
    }
    gt = {
        "title_block": [],
        "bom": [{"序号": "1", "名称": "吊杆", "单件重量": "2.5"}],
        "revisions": [],
        "technical_requirements": [],
    }
    s = score_gt_e_areas(gt, pred)
    b = s["by_area"]["bom"]
    assert b["tp"] == 1
    assert b["fp"] == 0 and b["fn"] == 0
    assert not b.get("wrong_detected")
    h = b["header"]
    # 序号+名称 对上；单重 vs 单件重量 → 各计 1 FP + 1 FN
    assert h["tp"] == 2
    assert h["fp"] == 1 and h["fn"] == 1
    # 整图 micro 只含正文
    assert s["tp"] == 1
    assert s["fp"] == 0 and s["fn"] == 0
    assert s["header"]["scope"] == "bom+revisions"
    assert s["header"]["tp"] == 2
    assert s["header"]["fp"] == 1 and s["header"]["fn"] == 1


def test_score_gt_e_bom_content_column_order_values():
    """列序一致才算正文相等；列名无关。"""
    from eval_console_service.gt_text import score_gt_e_areas

    pred = {
        "title_block": [],
        "bom": [{"A": "1", "B": "吊杆"}],
        "revisions": [],
        "technical_requirements": [],
    }
    gt = {
        "title_block": [],
        "bom": [{"X": "1", "Y": "吊杆"}],
        "revisions": [],
        "technical_requirements": [],
    }
    s = score_gt_e_areas(gt, pred)
    assert s["by_area"]["bom"]["tp"] == 1


def test_text_area_presence_align_fn_fp():
    from eval_console_service.gt_text import build_text_area_presence_align

    align = build_text_area_presence_align(
        table_tags_doc={
            "crops": [
                {"tags": ["bom", "title_block"]},
                {"fixed_tag": True, "region_type": "note"},
            ]
        },
        gt_e=None,
        pred_text_areas={
            "bom": [{"序号": "1"}],
            "title_block": [],
            "technical_requirements": [{"text": "1. 要求"}],
            "revisions": [{"a": 1}],
        },
    )
    assert "bom" in align["tp"]
    assert "technical_requirements" in align["tp"]
    assert "title_block" in align["fn"]  # 真值有、推理空
    assert "revisions" in align["fp"]  # 推理有、真值无


def test_expected_plan_area_vs_item_when_bom_absent():
    """无明细时：area 仍应审；item 应跳过（纯 grain，不靠规则名）。"""
    from eval_console_service.gt_text import (
        build_expected_text_audit_plan,
        text_rule_applicability_kind,
    )

    rules = [
        {
            "rule_id": "r_exist",
            "name": "每页有明细栏判定",
            "rule_type": "TEXT_AREA",
            "target_area_or_class": "bom",
            "audit_prompt": "每张图纸都有明细栏，若没有明细栏内容则判错",
            "text_audit_grain": "area",
        },
        {
            "rule_id": "r_weight",
            "name": "明细栏字段判定",
            "rule_type": "TEXT_AREA",
            "target_area_or_class": "bom",
            "audit_prompt": "明细表中要求必须有“重量”标识",
            "text_audit_grain": "item",
        },
        {
            "rule_id": "r_title_area",
            "name": "每页有标题栏",
            "rule_type": "TEXT_AREA",
            "target_area_or_class": "title_block",
            "audit_prompt": "必须有标题栏",
            "text_audit_grain": "area",
        },
        {
            "rule_id": "r_title_item",
            "name": "标题栏图号格式",
            "rule_type": "TEXT_AREA",
            "target_area_or_class": "title_block",
            "audit_prompt": "图号由三部分组成",
            "text_audit_grain": "item",
        },
    ]
    assert text_rule_applicability_kind(rules[0]) == "existence"
    assert text_rule_applicability_kind(rules[1]) == "field"
    assert text_rule_applicability_kind(rules[2]) == "existence"
    assert text_rule_applicability_kind(rules[3]) == "field"

    plan = build_expected_text_audit_plan(
        rules=rules,
        table_tags_doc={"crops": []},
        gt_e={"title_block": [], "bom": []},
    )
    by_id = {r["rule_id"]: r for r in plan["per_rule"]}
    assert by_id["r_exist"]["expected_status"] == "AUDITED"
    assert by_id["r_exist"]["text_audit_grain"] == "area"
    assert by_id["r_weight"]["expected_status"] == "SKIP"
    assert by_id["r_title_area"]["expected_status"] == "AUDITED"
    assert by_id["r_title_item"]["expected_status"] == "SKIP"


def test_text_audit_completeness_over_under_and_content():
    from eval_console_service.gt_text import (
        build_expected_text_audit_plan,
        build_text_area_presence_align,
        build_text_audit_completeness,
    )

    expected = build_expected_text_audit_plan(
        rules=[
            {
                "rule_id": "r_title",
                "name": "标题栏必须存在",
                "rule_type": "TEXT_AREA",
                "target_area_or_class": "title_block",
                "text_audit_grain": "area",
            },
            {
                "rule_id": "r_bom",
                "name": "明细判定",
                "rule_type": "TEXT_AREA",
                "target_area_or_class": "bom",
                "text_audit_grain": "item",
            },
            {
                "rule_id": "r_rev",
                "name": "变更判定",
                "rule_type": "TEXT_AREA",
                "target_area_or_class": "revisions",
                "text_audit_grain": "item",
            },
        ],
        table_tags_doc={"crops": [{"tags": ["title_block", "bom"]}]},
        gt_e={"title_block": [{"label": "图幅", "value": "A3"}], "bom": [{"序号": "1"}]},
    )
    # area 标题始终应审；item 的 bom 有块应审、revisions 无块应跳
    assert {r["rule_id"]: r["expected_status"] for r in expected["per_rule"]} == {
        "r_title": "AUDITED",
        "r_bom": "AUDITED",
        "r_rev": "SKIP",
    }
    align = build_text_area_presence_align(
        table_tags_doc={"crops": [{"tags": ["title_block", "bom"]}]},
        gt_e={"title_block": [{"label": "图幅", "value": "A3"}], "bom": [{"序号": "1"}]},
        pred_text_areas={
            "title_block": [],  # 漏提 → 少送审归因 OCR/VLM
            "bom": [{"序号": "1"}],
            "revisions": [{"改": "1"}],  # 多提 → 多送审
        },
    )
    comp = build_text_audit_completeness(
        expected_text=expected,
        pred_results=[
            {"rule_id": "r_title", "rule_type": "TEXT_AREA", "target": "title_block", "audit_status": "SKIP"},
            {"rule_id": "r_bom", "rule_type": "TEXT_AREA", "target": "bom", "audit_status": "FAIL"},
            {"rule_id": "r_rev", "rule_type": "TEXT_AREA", "target": "revisions", "audit_status": "PASS"},
        ],
        text_area_align=align,
        gt_e={"title_block": [{"label": "图幅", "value": "A3"}], "bom": [{"序号": "1"}]},
        pred_text_areas={
            "title_block": [],
            "bom": [{"序号": "1"}],
            "revisions": [{"改": "1"}],
        },
        gt_c_by_rule={
            "r_bom": {"expected_status": "PASS"},  # 内容不一致
        },
    )
    assert comp["under_audit_n"] == 1
    assert comp["under_audit"][0]["rule_id"] == "r_title"
    assert "OCR/VLM" in (comp["under_audit"][0].get("blame_zh") or "")
    assert comp["over_audit_n"] == 1
    assert comp["over_audit"][0]["rule_id"] == "r_rev"
    assert comp["content_mismatch_n"] == 1
    assert comp["content_mismatch"][0]["rule_id"] == "r_bom"
    bom_row = next(r for r in comp["per_rule"] if r["rule_id"] == "r_bom")
    assert bom_row["gt_fields"] and bom_row["gt_fields"][0].get("kind") in ("row", "kv")


def test_prefill_union_when_gt_covers_split_preds():
    """一块 GT-A table 覆盖推理拆开的多块时，预填取 tags 并集。"""
    gt_a = {
        "imageWidth": 100,
        "imageHeight": 100,
        "shapes": [
            {"label": "table", "points": [[0, 0], [80, 40]]},
        ],
    }
    rows = build_table_tag_editor_rows(
        gt_a,
        pred_tag_rows=[
            {"id": "t0", "bbox": [0, 0, 40, 40], "tags": ["title_block"]},
            {"id": "t1", "bbox": [40, 0, 80, 40], "tags": ["bom"]},
        ],
    )
    assert len(rows) == 1
    assert rows[0]["prefill_tags"] == ["title_block", "bom"]
    assert rows[0]["tags"] == ["title_block", "bom"]


def test_editor_rows_from_gt_a_and_expected_text():
    gt_a = {
        "imageWidth": 100,
        "imageHeight": 100,
        "shapes": [
            {"label": "table", "points": [[0, 0], [40, 40]]},
            {"label": "note", "points": [[50, 50], [80, 80]]},
            {"label": "drawing", "points": [[0, 50], [20, 70]]},
        ],
    }
    rows = build_table_tag_editor_rows(
        gt_a,
        pred_tag_rows=[
            {
                "id": "table_00",
                "bbox": [0, 0, 40, 40],
                "tags": ["title_block", "revisions"],
            }
        ],
    )
    assert len(rows) == 2
    table = next(r for r in rows if r["region_type"] == "table")
    note = next(r for r in rows if r["region_type"] == "note")
    assert table["prefill_tags"] == ["title_block", "revisions"]
    assert note["fixed_tag"] is True
    assert note["tags"] == ["technical_requirements"]

    doc = apply_table_tag_items(
        gt_a,
        [{"gt_crop_id": table["gt_crop_id"], "tags": ["bom"]}],
        drawing_id="d1",
    )
    assert doc["crops"]
    plan = build_expected_text_audit_plan(
        rules=[
            {
                "rule_id": "r1",
                "name": "图号",
                "rule_type": "TEXT_AREA",
                "target_area_or_class": "title_block",
                "text_audit_grain": "item",
            },
            {
                "rule_id": "r2",
                "name": "明细",
                "rule_type": "TEXT_AREA",
                "target_area_or_class": "bom",
                "text_audit_grain": "item",
            },
            {
                "rule_id": "r3",
                "name": "技术要求",
                "rule_type": "TEXT_AREA",
                "target_area_or_class": "technical_requirements",
                "text_audit_grain": "area",
            },
        ],
        table_tags_doc=doc,
        drawing_id="d1",
    )
    # 只保存了 bom；note 固定 tech 也在 apply 里写入
    assert "bom" in plan["areas_present"]
    assert "technical_requirements" in plan["areas_present"]
    by_id = {r["rule_id"]: r for r in plan["per_rule"]}
    assert by_id["r1"]["expected_status"] == "SKIP"  # item + 无 title
    assert by_id["r2"]["expected_status"] == "AUDITED"
    assert by_id["r3"]["expected_status"] == "AUDITED"  # area 或块存在


def test_remap_table_tags_follows_bbox_when_shape_index_shifts():
    from eval_console_service.gt_text import remap_table_tags_to_new_layout

    old_gt_a = {
        "shapes": [
            {"label": "table", "points": [[0, 0], [10, 0], [10, 10], [0, 10]]},
            {"label": "table", "points": [[20, 20], [40, 20], [40, 40], [20, 40]]},
        ]
    }
    old_doc = apply_table_tag_items(
        old_gt_a,
        [
            {"gt_crop_id": "gta_0000", "tags": ["title_block"]},
            {"gt_crop_id": "gta_0001", "tags": ["bom"]},
        ],
    )
    new_gt_a = {
        "shapes": [
            {"label": "drawing", "points": [[0, 0], [1, 0], [1, 1], [0, 1]]},
            {"label": "table", "points": [[0, 0], [10, 0], [10, 10], [0, 10]]},
            {"label": "table", "points": [[20, 20], [40, 20], [40, 40], [20, 40]]},
        ]
    }
    doc, stats = remap_table_tags_to_new_layout(old_doc, new_gt_a, drawing_id="d1")
    by = {c["gt_crop_id"]: c["tags"] for c in doc["crops"]}
    assert by["gta_0001"] == ["title_block"]
    assert by["gta_0002"] == ["bom"]
    assert stats["remapped_n"] == 2
    assert stats["dropped_n"] == 0


def test_remap_table_tags_drops_unmatched_old_boxes():
    from eval_console_service.gt_text import remap_table_tags_to_new_layout

    old_gt_a = {
        "shapes": [
            {"label": "table", "points": [[0, 0], [10, 0], [10, 10], [0, 10]]},
        ]
    }
    old_doc = apply_table_tag_items(
        old_gt_a, [{"gt_crop_id": "gta_0000", "tags": ["title_block"]}]
    )
    new_gt_a = {
        "shapes": [
            {"label": "table", "points": [[80, 80], [90, 80], [90, 90], [80, 90]]},
        ]
    }
    doc, stats = remap_table_tags_to_new_layout(old_doc, new_gt_a)
    assert stats["dropped_n"] == 1
    assert stats["remapped_n"] == 0
    assert not any("title_block" in (c.get("tags") or []) for c in doc["crops"])


def test_gt_e_explicit_empty_bom_not_present():
    from eval_console_service.gt_text import areas_present_from_gt_e

    gt = {
        "bom": [{"_explicit_empty": True}],
        "title_block": [{"label": "图号", "value": "A"}],
    }
    present = areas_present_from_gt_e(gt)
    assert "bom" not in present
    assert "title_block" in present


def test_normalize_gt_e_payload_keeps_additional_block():
    from eval_console_service.gt_text import normalize_gt_e_payload

    out = normalize_gt_e_payload(
        {
            "title_block": [{"label": "图号", "value": "A"}],
            "additional_block": [{"label": "底图总号", "value": None}],
            "bom": [],
        },
        drawing_id="d1",
    )
    assert out["drawing_id"] == "d1"
    assert out["additional_block"][0]["label"] == "底图总号"
    assert len(out["title_block"]) == 1

def test_field_match_key_fullwidth_paren_and_scale() -> None:
    from eval_console_service.gt_text import _field_match_key, score_gt_e_areas

    assert _field_match_key("借（通）用件登记") == _field_match_key("借(通)用件登记")
    assert _field_match_key("1：1") == _field_match_key("1:1")
    assert _field_match_key("1 : 1") == _field_match_key("1:1")
    # 明细列名：不因单位括号被当成同一键（评测侧不做重量同义）
    assert _field_match_key("单件重量") != _field_match_key("单件重量（kg）")

    pred = {
        "title_block": [{"label": "比例", "value": "1：1"}],
        "additional_block": [{"label": "借(通)用件登记", "value": "—"}],
        "bom": [],
        "revisions": [],
        "technical_requirements": [],
    }
    gt = {
        "title_block": [{"label": "比例", "value": "1:1"}],
        "additional_block": [{"label": "借（通）用件登记", "value": "—"}],
        "bom": [],
        "revisions": [],
        "technical_requirements": [],
    }
    s = score_gt_e_areas(gt, pred)
    assert s["by_area"]["title_block"]["f1"] == 1.0
    assert s["by_area"]["additional_block"]["f1"] == 1.0
