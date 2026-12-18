# -*- coding: utf-8 -*-
"""尺寸标注与文本区域审核。"""

from .resolver import resolve_audit_value
from .runner import audit_parsed_attribute, run_audit
from .schema_index import AuditSchemaIndex, get_audit_schema_index
from .text_runner import attach_text_audit_to_areas, run_text_audit
from .text_schema_index import TextAuditSchemaIndex, get_text_audit_schema_index

__all__ = [
    "audit_parsed_attribute",
    "run_audit",
    "run_text_audit",
    "attach_text_audit_to_areas",
    "resolve_audit_value",
    "AuditSchemaIndex",
    "get_audit_schema_index",
    "TextAuditSchemaIndex",
    "get_text_audit_schema_index",
]
