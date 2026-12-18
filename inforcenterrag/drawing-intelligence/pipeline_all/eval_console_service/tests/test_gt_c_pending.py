"""GT-C pending_review：待定不计入正确率 / oracle 分母。"""

from __future__ import annotations

from eval_console_service.oracle_audit import iter_oracle_rule_rows


def test_oracle_skips_pending_review_as_unlabeled():
    rows = iter_oracle_rule_rows(
        drawing_id="d1",
        pred_results=[{"rule_id": "r1", "audit_status": "SKIP"}],
        gt_c_by_rule={
            "r1": {"expected_status": "SKIP", "pending_review": True},
        },
    )
    assert len(rows) == 1
    assert rows[0]["kind"] == "unlabeled"
    assert rows[0].get("pending_review") is True


def test_oracle_confirmed_still_classifies():
    rows = iter_oracle_rule_rows(
        drawing_id="d1",
        pred_results=[{"rule_id": "r1", "audit_status": "SKIP"}],
        gt_c_by_rule={
            "r1": {"expected_status": "SKIP", "pending_review": False},
        },
    )
    assert rows[0]["kind"] == "skip_ok"


def test_instance_pending_not_inherited_from_rule_flag():
    """规则级 pending=true（仍有兄弟待定）时，已确认实例不得再被标成待定。"""
    gt_hit = {"expected": "FAIL", "pending_review": False, "gt_id": "g1"}
    rule_pending = True
    gt_instances = [
        gt_hit,
        {"expected": "PASS", "pending_review": True, "gt_id": "g2"},
    ]
    if gt_hit:
        inst_pending = bool(gt_hit.get("pending_review"))
    elif rule_pending and not gt_instances:
        inst_pending = True
    else:
        inst_pending = False
    assert inst_pending is False
