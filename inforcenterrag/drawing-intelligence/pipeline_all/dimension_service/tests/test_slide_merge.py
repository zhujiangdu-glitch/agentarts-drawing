"""滑动 OCR 切片合并单测。"""
from __future__ import annotations

import numpy as np
import pytest

from modules.ocr.core.geometry import poly_to_xyxy
from modules.ocr.core.sliding import (
    is_tile_edge_clipped,
    merge_slide_textboxes,
    slide_merge_nested_textboxes,
    slide_merge_textboxes,
)
from modules.ocr.core.types import SlideConfig, SlideNestedMergeConfig, TextBox


def _box(text: str, xy, score: float, tile) -> TextBox:
    x1, y1, x2, y2 = xy
    poly = np.array([[x1, y1], [x2, y1], [x2, y2], [x1, y2]], dtype=np.float32)
    return TextBox(poly=poly, text=text, rec_score=score, source="orig", tile=tile)


TILE_LEFT = (0, 0, 2000, 1755)
TILE_RIGHT = (482, 0, 2482, 1755)


class TestSlideMergeIoU:
    def test_iou_nms_keeps_higher_score(self):
        a = _box("A", (100, 100, 200, 130), 0.9, TILE_LEFT)
        b = _box("A", (105, 102, 205, 132), 0.7, TILE_RIGHT)
        kept = slide_merge_textboxes([a, b], iou_thresh=0.65)
        assert len(kept) == 1
        assert kept[0].rec_score == 0.9

    def test_iou_nms_same_score_prefers_larger_area(self):
        a = _box("A", (100, 100, 200, 130), 0.9, TILE_LEFT)
        b = _box("A", (102, 101, 180, 131), 0.9, TILE_RIGHT)
        kept = slide_merge_textboxes([a, b], iou_thresh=0.65)
        assert len(kept) == 1
        assert poly_to_xyxy(kept[0].poly)[2] - poly_to_xyxy(kept[0].poly)[0] == pytest.approx(100, abs=1)

    def test_low_iou_truncated_pair_not_merged_in_stage1(self):
        wide = _box("-100", (1972, 379, 2019, 417), 0.868, TILE_RIGHT)
        narrow = _box("10", (1975, 384, 2000, 415), 0.987, TILE_LEFT)
        kept = slide_merge_textboxes([wide, narrow], iou_thresh=0.65)
        assert len(kept) == 2


class TestSlideMergeNested:
    def test_edge_clipped_small_dropped(self):
        wide = _box("-100", (1972, 379, 2019, 417), 0.868, TILE_RIGHT)
        narrow = _box("10", (1975, 384, 2000, 415), 0.987, TILE_LEFT)
        assert is_tile_edge_clipped(narrow, 3.0)
        assert not is_tile_edge_clipped(wide, 3.0)

        slide = SlideConfig(
            iou_merge_thresh=0.65,
            nested_merge=SlideNestedMergeConfig(enabled=True),
        )
        merged, stats = merge_slide_textboxes([wide, narrow], slide)
        assert len(merged) == 1
        assert merged[0].text == "-100"
        assert stats["nested_merge"]["total_suppressed"] == 1

    def test_same_text_prefers_wide_non_edge(self):
        wide = _box("65", (1971, 586, 2014, 621), 1.0, TILE_RIGHT)
        narrow = _box("65", (1975, 590, 2000, 619), 0.973, TILE_LEFT)
        slide = SlideConfig(iou_merge_thresh=0.65, nested_merge=SlideNestedMergeConfig(enabled=True))
        merged, _ = merge_slide_textboxes([wide, narrow], slide)
        assert len(merged) == 1
        assert poly_to_xyxy(merged[0].poly)[2] == pytest.approx(2014, abs=1)

    def test_same_tile_nested_not_merged(self):
        wide = _box("AB", (100, 100, 200, 140), 0.8, TILE_LEFT)
        narrow = _box("A", (110, 110, 140, 130), 0.95, TILE_LEFT)
        slide = SlideConfig(iou_merge_thresh=0.65, nested_merge=SlideNestedMergeConfig(enabled=True))
        kept, stats = slide_merge_nested_textboxes([wide, narrow], slide)
        assert len(kept) == 2
        assert stats["total_suppressed"] == 0

    def test_nested_disabled_skips_stage2(self):
        wide = _box("-100", (1972, 379, 2019, 417), 0.868, TILE_RIGHT)
        narrow = _box("10", (1975, 384, 2000, 415), 0.987, TILE_LEFT)
        slide = SlideConfig(
            iou_merge_thresh=0.65,
            nested_merge=SlideNestedMergeConfig(enabled=False),
        )
        merged, stats = merge_slide_textboxes([wide, narrow], slide)
        assert len(merged) == 2
        assert stats["nested_merge"]["enabled"] is False
