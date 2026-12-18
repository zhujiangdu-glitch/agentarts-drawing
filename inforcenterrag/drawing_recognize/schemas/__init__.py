"""识图结果契约。"""

from drawing_recognize.schemas.page_result import (
    build_parse_payload,
    parse_pages_spec,
    wrap_text_areas,
)

__all__ = ["build_parse_payload", "parse_pages_spec", "wrap_text_areas"]
