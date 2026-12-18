"""混合规则分发器（gateway 兼容层）。"""

from audit_model_service.audit.dispatcher import AuditDispatcher, _apply_modification_suggestion

__all__ = ["AuditDispatcher", "_apply_modification_suggestion"]
