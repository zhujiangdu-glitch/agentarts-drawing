"""模板字段抽取用轻量 VLM Prompt（gateway 兼容层）。"""

from config_schema_service.template_config.prompts import (
    PROMPT_BUILDERS,
    build_bom_columns_prompt,
    build_revisions_columns_prompt,
    build_title_block_fields_prompt,
)

__all__ = [
    "PROMPT_BUILDERS",
    "build_bom_columns_prompt",
    "build_revisions_columns_prompt",
    "build_title_block_fields_prompt",
]
