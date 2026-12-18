"""dwg_drawing API 请求体单元测试。"""

from __future__ import annotations

import pytest

from dimension_service.api.dwg_drawing_routes import DwgExtractPathRequest


def test_dwg_extract_requires_pdf_path():
    with pytest.raises(ValueError, match="pdf_path"):
        DwgExtractPathRequest(json_path="/tmp/a.json")


def test_dwg_extract_accepts_file_path_alias():
    req = DwgExtractPathRequest(file_path="/tmp/a.pdf", json_path="/tmp/a.json")
    assert req.resolved_pdf_path == "/tmp/a.pdf"
