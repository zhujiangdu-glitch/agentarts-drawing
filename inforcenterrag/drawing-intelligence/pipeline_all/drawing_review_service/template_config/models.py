"""模板字段配置数据模型（gateway 兼容层）。"""

from config_schema_service.template_config.models import (
    EXTRACT_MODULES,
    FIELD_AREAS,
    FIELD_AREA_LABELS,
    ExtractJob,
    ExtractJobStatus,
    ExtractStep,
    StepStatus,
    TemplateConfig,
    TemplateRecord,
    TemplateStatus,
    empty_fields,
)

__all__ = [
    "EXTRACT_MODULES",
    "FIELD_AREAS",
    "FIELD_AREA_LABELS",
    "ExtractJob",
    "ExtractJobStatus",
    "ExtractStep",
    "StepStatus",
    "TemplateConfig",
    "TemplateRecord",
    "TemplateStatus",
    "empty_fields",
]
