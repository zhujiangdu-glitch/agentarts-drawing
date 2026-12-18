"""标准条文抽取与规则映射 Prompt（gateway 兼容层）。"""

from standard_service.standards.prompts import (
    EXTRACT_CANDIDATES_SYSTEM,
    build_extract_user_text,
    build_map_rules_system,
)

__all__ = [
    "EXTRACT_CANDIDATES_SYSTEM",
    "build_extract_user_text",
    "build_map_rules_system",
]
