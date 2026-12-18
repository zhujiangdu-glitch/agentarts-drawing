"""[GATEWAY-PROXY] 兼容 shim：实现见 pipeline_shared.text_parse_status。"""

from pipeline_shared.text_parse_status import (  # noqa: F401
    assess_text_parse_outcome,
    load_merged_sources_errors,
    text_area_has_content,
    text_parse_pipeline_finished,
)

__all__ = [
    "assess_text_parse_outcome",
    "load_merged_sources_errors",
    "text_area_has_content",
    "text_parse_pipeline_finished",
]
