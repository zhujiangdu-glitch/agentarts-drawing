"""dimension 远程客户端测试。"""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from drawing_review_service.parse.dimension_client import (
    DimensionServiceClient,
    DimensionServiceConfig,
    DimensionServiceError,
)


def test_fetch_attribute_types_parses_response():
    client = DimensionServiceClient(DimensionServiceConfig(base_url="http://example.com"))
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "version": "1.0",
        "count": 2,
        "items": [{"id": "radius", "label_zh": "半径标注", "label_en": "radius"}],
    }
    with patch.object(client, "_request_with_retry", return_value=mock_resp):
        data = client.fetch_attribute_types()
    assert data["count"] == 2
    assert data["items"][0]["id"] == "radius"


def test_extract_by_upload_raises_on_http_error(tmp_path):
    client = DimensionServiceClient(DimensionServiceConfig(base_url="http://example.com"))
    img = tmp_path / "a.png"
    img.write_bytes(b"fake")
    mock_resp = MagicMock()
    mock_resp.status_code = 500
    mock_resp.text = "internal error"
    with patch.object(client, "_request_with_retry", return_value=mock_resp):
        with pytest.raises(DimensionServiceError):
            client.extract_by_upload(img)


def test_page_artifact_meta():
    doc = {
        "pages": [
            {
                "page_index": 1,
                "output_dir": "/tmp/out",
                "image_path": "/tmp/out/page.png",
                "artifact_paths": {"merged_json": "/tmp/out/m.json", "export_csv": "/tmp/out/a.csv"},
            }
        ]
    }
    meta = DimensionServiceClient.page_artifact_meta(doc)
    assert meta["annotation_output_dir"] == "/tmp/out"
    assert meta["merged_json"] == "/tmp/out/m.json"
