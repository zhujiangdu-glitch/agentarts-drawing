"""解析产物 → dimension_models 适配。"""

from audit_engine_service.adapters.di_dimension_parse import (
    parse_dimension_row,
    parse_dimension_task_result,
)
from audit_engine_service.adapters.resolve_annotation_context import (
    classify_annotation_for_subtype_rule,
    resolve_annotation_context,
    resolve_context_from_annotation,
    subtype_rule_applies,
)

__all__ = [
    "parse_dimension_row",
    "parse_dimension_task_result",
    "resolve_annotation_context",
    "resolve_context_from_annotation",
    "subtype_rule_applies",
    "classify_annotation_for_subtype_rule",
]
