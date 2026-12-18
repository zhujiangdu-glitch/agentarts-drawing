"""[GATEWAY-PROXY] audit-engine-service HTTP 客户端。

enabled=true 时 HTTP 调用；enabled=false 时进程内加载 schema / 跑审核。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import requests

from drawing_review_service.config.loader import ReviewServiceConfig
from drawing_review_service.logging.job_context import job_logger
from drawing_review_service.models.schemas import ReviewReport, UnifiedDrawingModel

logger = logging.getLogger(__name__)


class AuditEngineServiceError(RuntimeError):
    pass


def _engine_base(cfg: ReviewServiceConfig) -> str:
    return str(getattr(cfg, "audit_engine_base_url", "") or "http://127.0.0.1:8075").rstrip("/")


def _engine_timeout(cfg: ReviewServiceConfig) -> int:
    return int(getattr(cfg, "audit_engine_timeout_sec", None) or 300)


def _load_drawing_schema_local() -> Dict[str, Any]:
    from audit_engine_service.audit.schema_index import get_audit_schema_index
    from audit_engine_service.config import load_config as load_engine_config

    engine_cfg = load_engine_config()
    return get_audit_schema_index(engine_cfg.drawing_audit_schema, reload=True).rule_editor_config()


def _load_text_schema_local() -> Dict[str, Any]:
    from audit_engine_service.audit.text_schema_index import get_text_audit_schema_index
    from audit_engine_service.config import load_config as load_engine_config

    engine_cfg = load_engine_config()
    return get_text_audit_schema_index(engine_cfg.text_audit_schema, reload=True).rule_editor_config()


def _fetch_field_library(cfg: ReviewServiceConfig) -> Dict[str, Any]:
    """审核时拉取字段库，供「全部属性」存在性检查展开。"""
    try:
        from drawing_review_service.template_config.client import fetch_template_config

        data = fetch_template_config(cfg)
        fields = data.get("fields") if isinstance(data, dict) else None
        if isinstance(fields, dict):
            return {"fields": fields}
    except Exception as e:
        logger.warning("审核前拉取字段库失败，全部属性存在性检查可能不可用: %s", e)
    return {"fields": {}}


def fetch_drawing_rule_editor_schema(cfg: ReviewServiceConfig) -> Dict[str, Any]:
    """绘图区规则编辑器 schema（权威：audit-engine drawing_audit_parameter_schema.yaml）。"""
    if not getattr(cfg, "audit_engine_enabled", False):
        return _load_drawing_schema_local()

    url = f"{_engine_base(cfg)}/v1/rule-editor/schema"
    try:
        r = requests.get(url, timeout=min(60, _engine_timeout(cfg)))
        if r.status_code >= 400:
            raise AuditEngineServiceError(f"audit-engine schema HTTP {r.status_code}: {r.text[:300]}")
        data = r.json()
        if not isinstance(data, dict):
            raise AuditEngineServiceError("audit-engine drawing schema 响应无效")
        return data
    except Exception as e:
        logger.warning("audit-engine drawing schema HTTP 失败，回退本地 YAML: %s", e)
        return _load_drawing_schema_local()


def fetch_text_rule_editor_schema(cfg: ReviewServiceConfig) -> Dict[str, Any]:
    """文本区规则编辑器 schema（权威：audit-engine text_audit_parameter_schema.yaml）。"""
    if not getattr(cfg, "audit_engine_enabled", False):
        return _load_text_schema_local()

    url = f"{_engine_base(cfg)}/v1/rule-editor/text-schema"
    try:
        r = requests.get(url, timeout=min(60, _engine_timeout(cfg)))
        if r.status_code >= 400:
            raise AuditEngineServiceError(f"audit-engine text-schema HTTP {r.status_code}: {r.text[:300]}")
        data = r.json()
        if not isinstance(data, dict):
            raise AuditEngineServiceError("audit-engine text schema 响应无效")
        return data
    except Exception as e:
        logger.warning("audit-engine text schema HTTP 失败，回退本地 YAML: %s", e)
        return _load_text_schema_local()


def call_audit_engine_service(
    cfg: ReviewServiceConfig,
    drawing: UnifiedDrawingModel,
    rule_ids: List[str],
    *,
    job_id: str = "",
    job_label: str = "",
    page_1based: Optional[int] = None,
) -> ReviewReport:
    """调用 audit-engine-service，返回 ReviewReport。"""
    if not rule_ids:
        return ReviewReport(overall_status="PASS", results=[], summary={"total_rules": 0, "passed": 0, "failed": 0})

    log = job_logger(
        __name__,
        job_id=job_id or None,
        job_label=job_label or None,
        stage="audit",
    )
    page = int(page_1based or getattr(drawing, "page_1based", None) or 1)
    field_library = _fetch_field_library(cfg)

    if not getattr(cfg, "audit_engine_enabled", False):
        from audit_engine_service.config import load_config as load_engine_config
        from audit_engine_service.runner import run_audit_from_registry

        engine_cfg = load_engine_config()
        data = run_audit_from_registry(
            engine_cfg,
            drawing.to_dict(),
            list(rule_ids),
            job_id=job_id,
            job_label=job_label,
            page_1based=page,
            field_library=field_library,
        )
        report = ReviewReport.from_dict(data)
        log.info("进程内 audit-engine overall=%s rules=%d", report.overall_status, len(rule_ids))
        return report

    base = _engine_base(cfg)
    url = f"{base}/v1/audit/run"
    payload = {
        "job_id": job_id,
        "job_label": job_label,
        "unified_drawing": drawing.to_dict(),
        "rule_ids": list(rule_ids),
        "page_1based": page,
        "field_library": field_library,
    }
    log.info("请求 audit-engine-service %s rules=%d", url, len(rule_ids))
    try:
        r = requests.post(url, json=payload, timeout=_engine_timeout(cfg))
    except requests.RequestException as e:
        raise AuditEngineServiceError(f"audit-engine-service 不可达: {e}") from e

    if r.status_code >= 400:
        detail = r.text[:500]
        try:
            detail = r.json().get("detail", detail)
        except Exception:
            pass
        raise AuditEngineServiceError(f"audit-engine-service HTTP {r.status_code}: {detail}")

    data = r.json()
    report = ReviewReport.from_dict(data)
    log.info("audit-engine-service 返回 overall=%s", report.overall_status)
    return report
