"""调用版面检测 API。"""

from __future__ import annotations

from pipeline_shared.layout_client import LayoutClientError, detect_layout, detect_layout_upload

__all__ = ["LayoutClientError", "detect_layout", "detect_layout_upload"]
