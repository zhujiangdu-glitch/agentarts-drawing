"""dwg_drawing 检测可视化与 model_client 单元测试。"""

from __future__ import annotations

from dimension_service.dwg_drawing.detection_format import (
    api_detections_to_layout_dets,
    api_detections_to_symbol_dets,
)
from dimension_service.dwg_drawing.model_client import ModelDetectOutcome, _parse_outcome


def test_parse_outcome_reads_meta_elapsed():
    outcome = _parse_outcome(
        {
            "detections": [{"bbox": [0, 0, 1, 1], "confidence": 0.9, "label": "drawing"}],
            "meta": {"elapsed_sec": 0.42},
        }
    )
    assert isinstance(outcome, ModelDetectOutcome)
    assert len(outcome.detections) == 1
    assert outcome.elapsed_sec == 0.42


def test_api_detections_to_layout_dets():
    dets = api_detections_to_layout_dets(
        [{"bbox": [1, 2, 3, 4], "confidence": 0.8, "label": "note"}]
    )
    assert dets[0]["xyxy"] == [1.0, 2.0, 3.0, 4.0]
    assert dets[0]["class_name"] == "note"


def test_api_detections_to_symbol_dets():
    dets = api_detections_to_symbol_dets(
        [{"bbox": [10, 20, 30, 40], "confidence": 0.7, "label": "孔标注"}]
    )
    assert dets[0]["class_name"] == "孔标注"
    assert dets[0]["class_id"] == 0
