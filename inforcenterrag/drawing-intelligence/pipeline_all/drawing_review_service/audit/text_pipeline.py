"""LLM 文本区域审核管道（gateway 兼容层）。"""

from audit_model_service.audit.text_pipeline import TEXT_AUDIT_SYSTEM, run_text_audit

__all__ = ["TEXT_AUDIT_SYSTEM", "run_text_audit"]
