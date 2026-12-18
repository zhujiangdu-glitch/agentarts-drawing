"""真值送审 vs GT-C 口径。"""

from eval_console_service.oracle_audit import classify_oracle_row, iter_oracle_rule_rows, summarize_oracle_rows


def test_classify_missing_extra_skip_wrong():
    assert classify_oracle_row("SKIP", "PASS") == "missing"
    assert classify_oracle_row("", "FAIL") == "missing"
    assert classify_oracle_row("PASS", "SKIP") == "extra"
    assert classify_oracle_row("SKIP", "SKIP") == "skip_ok"
    assert classify_oracle_row("PASS", "PASS") == "content_ok"
    assert classify_oracle_row("FAIL", "PASS") == "content_wrong"
    assert classify_oracle_row("PASS", "") is None


def test_iter_and_summarize_oracle_rows():
    rows = iter_oracle_rule_rows(
        drawing_id="d1",
        pred_results=[
            {"rule_id": "r1", "audit_status": "SKIP"},
            {"rule_id": "r2", "audit_status": "PASS"},
            {"rule_id": "r3", "audit_status": "FAIL"},
        ],
        gt_c_by_rule={
            "r1": {"expected_status": "PASS"},
            "r2": {"expected_status": "SKIP"},
            "r3": {"expected_status": "FAIL"},
            "r4": {"expected_status": "SKIP"},
        },
        text_rule_ids=["r1", "r2", "r3", "r4"],
    )
    by_id = {r["rule_id"]: r["kind"] for r in rows}
    assert by_id["r1"] == "missing"
    assert by_id["r2"] == "extra"
    assert by_id["r3"] == "content_ok"
    assert by_id["r4"] == "skip_ok"
    s = summarize_oracle_rows(rows)
    assert s["missing_n"] == 1
    assert s["extra_n"] == 1
    assert s["skip_ok_n"] == 1
    assert s["content_ok_n"] == 1
    assert s["scored_n"] == 4
    assert s["content_audited_n"] == 1
    assert s["content_ok_rate"] == 1.0
    assert s["content_wrong_n"] == 0
    assert s["content_wrong_rate"] == 0.0
