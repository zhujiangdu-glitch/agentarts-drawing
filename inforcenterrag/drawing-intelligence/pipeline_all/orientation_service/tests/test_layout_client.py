"""layout client upload 单测。"""

from unittest.mock import MagicMock, patch

import pytest

from orientation_service.layout_client import LayoutClientError, detect_layout_upload


def test_detect_layout_upload_posts_multipart(tmp_path):
    img = tmp_path / "a.png"
    img.write_bytes(b"png-bytes")
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"detections": [], "meta": {"image_width": 100, "image_height": 100}}

    with patch("pipeline_shared.ai_model_client.requests.post", return_value=mock_resp) as post:
        data = detect_layout_upload(str(img), base_url="http://example.com", conf=0.5)

    assert data["detections"] == []
    post.assert_called_once()
    args, kwargs = post.call_args
    assert args[0] == "http://example.com/v1/drawing/layout/detect"
    assert "files" in kwargs
    assert kwargs["data"]["conf"] == "0.5"


def test_detect_layout_upload_routes_configured_service_to_drawing(tmp_path):
    img = tmp_path / "a.png"
    img.write_bytes(b"png-bytes")
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"detections": [], "meta": {}}

    with patch("pipeline_shared.ai_model_client.requests.post", return_value=mock_resp) as post:
        data = detect_layout_upload(str(img), base_url="http://127.0.0.1:8119", conf=0.5)

    assert data["detections"] == []
    args, _kwargs = post.call_args
    assert args[0] == "http://127.0.0.1:8119/v1/drawing/layout/detect"


def test_detect_layout_upload_missing_file():
    with pytest.raises(LayoutClientError, match="图像不存在"):
        detect_layout_upload("/no/such/file.png", base_url="http://example.com")
