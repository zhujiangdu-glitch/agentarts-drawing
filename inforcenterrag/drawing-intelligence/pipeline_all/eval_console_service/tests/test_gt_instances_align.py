"""gt_instances / gt_align / gt_vlm 冒烟：用 tmp 样例。"""

from __future__ import annotations

import json
from pathlib import Path

from eval_console_service.gt_align import (
    build_expected_audit_plan,
    gt_instance_matches_rule_target,
    match_gt_pred_annotations,
)
from eval_console_service.gt_instances import (
    build_instances_from_gt_b,
    split_ocr_det_labelme,
    validate_yolo_mirrors_against_gt_b,
)
from eval_console_service.gt_vlm import (
    apply_gt_g_items,
    build_gt_g_editor_rows,
    extract_feature_from_vlm,
    normalize_tolerance_feature,
)

TMP = Path(__file__).resolve().parents[2] / "tmp"


def test_tmp_sample_instances_and_ocr_split():
    if not TMP.is_dir():
        return
    det = json.loads((TMP / "目标检测" / "00_8TCX-A17002-5-20mm-00.json").read_text(encoding="utf-8"))
    ocr = json.loads((TMP / "ocr检测" / "00_8TCX-A17002-5-20mm-00.json").read_text(encoding="utf-8"))
    split = split_ocr_det_labelme(ocr)
    assert split["meta"]["yolo_n"] == 4
    assert split["meta"]["ocr_n"] == 9
    check = validate_yolo_mirrors_against_gt_b(split["yolo_shapes"], det)
    assert check["matched_n"] == 4
    inst = build_instances_from_gt_b(
        det,
        drawing_id="00_8TCX-A17002-5-20mm-00",
        ocr_regions=split["ocr_regions"],
    )
    assert inst["summary"]["annotation_n"] == 4
    assert any(a["class_id"] == "geometric_tolerance" for a in inst["annotations"])
    assert any(a["class_id"] == "dimension_tolerance" for a in inst["annotations"])
    # OCR 小框应挂到父框
    assert inst["summary"]["ocr_attached_n"] >= 1

    plan = build_expected_audit_plan(
        inst,
        [
            {
                "rule_id": "r_gdt",
                "name": "形位",
                "rule_type": "KNOWN_ANNOTATION",
                "target_area_or_class": "geometric_tolerance",
            },
            {
                "rule_id": "r_round",
                "name": "圆度",
                "rule_type": "KNOWN_ANNOTATION",
                "target_area_or_class": "roundness",
            },
        ],
    )
    assert plan["expected_audited_n"] == 1
    assert plan["expected_skip_rules_n"] == 1

    # 模拟 pred 漏检 1 个
    pred = [
        {"annotation_id": "p1", "class_name": "geometric_tolerance", "bbox": inst["annotations"][0]["bbox"]},
    ]
    align = match_gt_pred_annotations(inst, pred)
    assert align["summary"]["tp"] == 1
    assert align["summary"]["fn"] == 3


def test_gt_g_fine_expected_and_prefill():
    assert normalize_tolerance_feature("垂直度") == "perpendicularity"
    assert extract_feature_from_vlm({"feature": "圆度"}) == ("roundness", "圆度")

    inst = {
        "drawing_id": "d1",
        "annotations": [
            {
                "gt_ann_id": "gtb_0000",
                "class_id": "geometric_tolerance",
                "class_zh": "形位公差",
                "bbox": [0, 0, 10, 10],
                "attributes": {},
            },
            {
                "gt_ann_id": "gtb_0001",
                "class_id": "dimension_tolerance",
                "class_zh": "尺寸公差",
                "bbox": [20, 20, 30, 30],
                "attributes": {},
            },
        ],
    }
    rule_fine = {
        "rule_id": "r_perp",
        "name": "垂直度",
        "rule_type": "KNOWN_ANNOTATION",
        "target_area_or_class": "geometric_tolerance",
        "annotation_type": {"value": "perpendicularity", "label_zh": "垂直度"},
    }
    # 未标细类 → 细类规则不命中
    assert not gt_instance_matches_rule_target(inst["annotations"][0], rule_fine)
    plan0 = build_expected_audit_plan(inst, [rule_fine])
    assert plan0["expected_audited_n"] == 0
    assert plan0["per_rule"][0]["applicability"] == "fine"

    updated, vlm_doc = apply_gt_g_items(
        inst,
        [{"gt_ann_id": "gtb_0000", "tolerance_feature": "perpendicularity"}],
        drawing_id="d1",
    )
    assert updated["annotations"][0]["attributes"]["tolerance_feature"] == "perpendicularity"
    assert vlm_doc["_meta"]["filled_n"] == 1
    assert gt_instance_matches_rule_target(updated["annotations"][0], rule_fine)
    plan1 = build_expected_audit_plan(updated, [rule_fine])
    assert plan1["expected_audited_n"] == 1

    # 错误细类不命中
    wrong, _ = apply_gt_g_items(
        inst,
        [{"gt_ann_id": "gtb_0000", "tolerance_feature": "roundness"}],
        drawing_id="d1",
    )
    assert not gt_instance_matches_rule_target(wrong["annotations"][0], rule_fine)

    rows = build_gt_g_editor_rows(
        inst,
        [
            {
                "annotation_id": "p1",
                "bbox": [0, 0, 10, 10],
                "vlm_json": {"feature": "垂直度"},
            }
        ],
    )
    gdt_row = next(r for r in rows if r["gt_ann_id"] == "gtb_0000")
    assert gdt_row["needs_subtype"] is True
    assert gdt_row["prefill_tolerance_feature"] == "perpendicularity"
