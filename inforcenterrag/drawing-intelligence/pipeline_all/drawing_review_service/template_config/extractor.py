"""VLM 轻量字段名抽取（gateway 兼容层）。"""

from config_schema_service.template_config.extractor import (
    extract_module_fields,
    merge_field_lists,
    normalize_field_names,
    parse_fields_from_vlm_result,
    validate_area,
)

__all__ = [
    "extract_module_fields",
    "merge_field_lists",
    "normalize_field_names",
    "parse_fields_from_vlm_result",
    "validate_area",
]
