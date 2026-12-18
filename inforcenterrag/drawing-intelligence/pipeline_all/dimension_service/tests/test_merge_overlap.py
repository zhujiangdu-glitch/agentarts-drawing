# -*- coding: utf-8 -*-
"""OCR 与 YOLO/VLM 合并去重单测。"""

from __future__ import annotations

import sys
from pathlib import Path

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from dimension_service.modules.result_export.merge import ocr_overlap_valid_targets


# fdab939 导出序号 57/58：参考尺寸 (157.5)
_OCR_157 = [1982.0, 537.0, 2033.0, 660.0]
_YOLO_157 = [1988.0, 552.0, 2033.0, 658.0]


def test_ocr_ratio_only_insufficient_for_nested_yolo():
    assert not ocr_overlap_valid_targets(
        _OCR_157,
        [_YOLO_157],
        ocr_ratio=0.8,
        yolo_ratio=0.0,
    )


def test_yolo_ratio_filters_nested_case_57_58():
    assert ocr_overlap_valid_targets(
        _OCR_157,
        [_YOLO_157],
        ocr_ratio=0.8,
        yolo_ratio=0.9,
    )


def test_ocr_ratio_filters_when_ocr_mostly_inside_yolo():
    ocr = [100.0, 100.0, 200.0, 120.0]
    yolo = [90.0, 95.0, 210.0, 125.0]
    assert ocr_overlap_valid_targets(
        ocr,
        [yolo],
        ocr_ratio=0.8,
        yolo_ratio=0.9,
    )


def test_no_filter_when_boxes_disjoint():
    assert not ocr_overlap_valid_targets(
        [0.0, 0.0, 10.0, 10.0],
        [[100.0, 100.0, 120.0, 120.0]],
        ocr_ratio=0.8,
        yolo_ratio=0.9,
    )
