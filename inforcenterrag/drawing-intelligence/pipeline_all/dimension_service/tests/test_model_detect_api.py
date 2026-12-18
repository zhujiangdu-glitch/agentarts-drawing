"""model_detect API 单元测试（不加载模型）。"""

from __future__ import annotations

import pytest

from dimension_service.api.model_detect import (
    ImagePathRequest,
    LayoutDetectRequest,
    SymbolDetectRequest,
    _detections_to_items,
)


def test_image_path_request_requires_path():
    with pytest.raises(ValueError, match="image_path"):
        ImagePathRequest()


def test_layout_detect_request_accepts_file_path_alias():
    req = LayoutDetectRequest(file_path="/tmp/a.png", conf=0.6)
    assert req.resolved_path == "/tmp/a.png"
    assert req.conf == 0.6


def test_symbol_detect_request_slice_optional():
    req = SymbolDetectRequest(image_path="/tmp/b.png")
    assert req.resolved_path == "/tmp/b.png"
    assert req.slice_enabled is None


def test_detections_to_items_xyxy():
    items = _detections_to_items(
        [
            {
                "xyxy": [1.0, 2.0, 3.0, 4.0],
                "confidence": 0.88,
                "class_name": "drawing",
            },
            {"xyxy": [0, 0], "confidence": 0.5, "class_name": "skip"},
        ]
    )
    assert len(items) == 1
    assert items[0].bbox == [1.0, 2.0, 3.0, 4.0]
    assert items[0].confidence == 0.88
    assert items[0].label == "drawing"
