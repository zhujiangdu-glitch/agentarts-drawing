"""方向投票逻辑单测。"""

from orientation_service.vote import collect_vote_slices, vote_by_pred_deg


def test_collect_slices_top_k_and_labels():
    resp = {
        "detections": [
            {"label": "table", "bbox": [0, 0, 100, 100], "confidence": 0.9},
            {"label": "note", "bbox": [0, 0, 50, 50], "confidence": 0.8},
            {"label": "title_block", "bbox": [0, 0, 200, 200], "confidence": 0.95},
        ]
    }
    slices, n = collect_vote_slices(resp, 1000, 1000, top_k=1, vote_labels={"table", "note"})
    assert n == 2
    assert len(slices) == 1
    assert slices[0]["label"] == "table"


def test_vote_majority():
    winner, counts, tied = vote_by_pred_deg(
        [{"pred_deg": 90}, {"pred_deg": 90}, {"pred_deg": 0}]
    )
    assert winner == 90
    assert counts["90"] == 2
    assert tied is False


def test_vote_tie_break_up_left_down_right():
    # 上(0) vs 左(270) 并列 → 上赢
    winner, _, tied = vote_by_pred_deg([{"pred_deg": 0}, {"pred_deg": 270}])
    assert winner == 0
    assert tied is True

    # 左 vs 下 并列 → 左(270)赢
    winner2, _, _ = vote_by_pred_deg([{"pred_deg": 270}, {"pred_deg": 180}])
    assert winner2 == 270


def test_vote_empty_slices():
    winner, counts, tied = vote_by_pred_deg([])
    assert winner == 0
    assert all(v == 0 for v in counts.values())
    assert tied is True  # 全 0 票视为并列，取优先级最高方向 0°
