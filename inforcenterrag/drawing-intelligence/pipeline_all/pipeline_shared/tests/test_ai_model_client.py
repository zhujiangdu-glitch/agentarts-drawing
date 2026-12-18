"""ai-model-service HTTP 客户端单测。"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from pipeline_shared.ai_model_client import (
    AiModelClientError,
    detections_from_response,
    drawing_layout_detect,
    ocr_items_to_paddle_page,
)
from pipeline_shared.layout_client import LayoutClientError, fetch_layout_detections


def test_detections_from_response_normalizes_bbox():
    dets = detections_from_response(
        {"detections": [{"bbox": [1, 2, 3, 4], "confidence": 0.9, "label": "drawing"}]}
    )
    assert dets[0]["xyxy"] == [1.0, 2.0, 3.0, 4.0]
    assert dets[0]["class_name"] == "drawing"


def test_ocr_items_to_paddle_page():
    page = ocr_items_to_paddle_page(
        [{"text": "12", "score": 0.8, "bbox": [0, 1, 2, 3]}]
    )
    assert page["rec_texts"] == ["12"]
    assert page["rec_boxes"][0] == [0.0, 1.0, 2.0, 3.0]


def test_drawing_layout_detect_posts_multipart(tmp_path):
    img = tmp_path / "a.png"
    img.write_bytes(b"png-bytes")
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "detections": [{"bbox": [0, 0, 1, 1], "confidence": 0.5, "label": "drawing"}],
        "meta": {},
    }
    with patch("pipeline_shared.ai_model_client.requests.post", return_value=mock_resp) as post:
        data = drawing_layout_detect(img, base_url="http://127.0.0.1:8100", conf=0.5)
    assert len(data["detections"]) == 1
    assert post.call_args[0][0] == "http://127.0.0.1:8100/v1/drawing/layout/detect"
    assert "files" in post.call_args[1]


def test_drawing_layout_detect_direct_sends_bearer(tmp_path, monkeypatch):
    img = tmp_path / "a.png"
    img.write_bytes(b"png-bytes")
    monkeypatch.setenv("COMPUTE_ACCESS", "direct")
    monkeypatch.setenv("COMPUTE_API_KEY", "layout-secret")
    monkeypatch.setenv("COMPUTE_API_KEY_HEADER", "Authorization")
    monkeypatch.delenv("DRAWING_LAYOUT_URL", raising=False)
    monkeypatch.delenv("DRAWING_LAYOUT_MODEL", raising=False)
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"detections": [], "meta": {}}
    with patch("pipeline_shared.ai_model_client.requests.post", return_value=mock_resp) as post:
        drawing_layout_detect(img, base_url="http://10.0.66.87:8119")
    assert post.call_args[1]["headers"]["Authorization"] == "Bearer layout-secret"
    assert "model" not in (post.call_args[1]["data"] or {})


def test_drawing_layout_detect_proxy_sends_model_and_key(tmp_path, monkeypatch):
    img = tmp_path / "a.png"
    img.write_bytes(b"png-bytes")
    monkeypatch.setenv("COMPUTE_ACCESS", "proxy")
    monkeypatch.setenv("COMPUTE_API_KEY", "proxy-secret")
    monkeypatch.setenv("COMPUTE_API_KEY_HEADER", "X-Api-Key")
    monkeypatch.setenv("DRAWING_LAYOUT_MODEL", "layout_rtdetr")
    monkeypatch.setenv(
        "DRAWING_LAYOUT_URL",
        "https://gateway.example/inference/v1/drawing/layout/detect",
    )
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"detections": [], "meta": {}}
    with patch("pipeline_shared.ai_model_client.requests.post", return_value=mock_resp) as post:
        drawing_layout_detect(img, base_url="http://10.0.66.87:8119", conf=0.4)
    assert post.call_args[0][0] == "https://gateway.example/inference/v1/drawing/layout/detect"
    assert post.call_args[1]["data"]["model"] == "layout_rtdetr"
    assert post.call_args[1]["data"]["conf"] == "0.4"
    assert post.call_args[1]["headers"]["X-Api-Key"] == "proxy-secret"


def test_drawing_layout_detect_uses_explicit_endpoint(tmp_path, monkeypatch):
    img = tmp_path / "a.png"
    img.write_bytes(b"png-bytes")
    monkeypatch.setenv("DRAWING_LAYOUT_URL", "http://layout.example/detect")
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"detections": [], "meta": {}}
    with patch("pipeline_shared.ai_model_client.requests.post", return_value=mock_resp) as post:
        drawing_layout_detect(img, base_url="http://127.0.0.1:8100")
    assert post.call_args[0][0] == "http://layout.example/detect"
    assert "model" not in (post.call_args[1]["data"] or {})


def test_drawing_layout_detect_retries_429(tmp_path):
    img = tmp_path / "a.png"
    img.write_bytes(b"png-bytes")
    busy = MagicMock()
    busy.status_code = 429
    busy.text = "busy"
    busy.json.return_value = {"detail": "busy"}
    ok = MagicMock()
    ok.status_code = 200
    ok.json.return_value = {"detections": [], "meta": {}}
    with patch("pipeline_shared.ai_model_client.time.sleep"):
        with patch(
            "pipeline_shared.ai_model_client.requests.post",
            side_effect=[busy, ok],
        ) as post:
            drawing_layout_detect(img, base_url="http://127.0.0.1:8100")
    assert post.call_count == 2


def test_fetch_layout_detections_uses_drawing_api(tmp_path):
    img = tmp_path / "a.png"
    img.write_bytes(b"png-bytes")
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "detections": [{"bbox": [1, 2, 3, 4], "confidence": 0.8, "label": "note"}],
        "meta": {},
    }
    with patch("pipeline_shared.ai_model_client.requests.post", return_value=mock_resp):
        dets = fetch_layout_detections(
            str(img), base_url="http://127.0.0.1:8119", conf=0.5, mode="path"
        )
    assert dets[0]["class_name"] == "note"


def test_drawing_layout_detect_missing_file():
    with pytest.raises(AiModelClientError, match="图像不存在"):
        drawing_layout_detect("/no/such/file.png", base_url="http://127.0.0.1:8100")


def test_fetch_layout_wraps_client_error():
    with pytest.raises(LayoutClientError, match="图像不存在"):
        fetch_layout_detections(
            "/no/such/file.png", base_url="http://127.0.0.1:8100", mode="upload"
        )
