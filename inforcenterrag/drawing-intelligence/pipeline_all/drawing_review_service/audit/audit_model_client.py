"""[GATEWAY-PROXY] audit-model-service HTTP 客户端。

enabled=true 时 gateway 热路径仅走本模块 POST /v1/audit/run；
enabled=false 时 fallback 经 shim 导入 audit_model_service.audit.AuditDispatcher。
"""

from __future__ import annotations

import logging
from typing import List

import requests

from drawing_review_service.config.loader import ReviewServiceConfig
from drawing_review_service.logging.job_context import job_logger
from drawing_review_service.models.schemas import ReviewReport, UnifiedDrawingModel

logger = logging.getLogger(__name__)


class AuditModelServiceError(RuntimeError):
    pass


def call_audit_model_service(
    cfg: ReviewServiceConfig,
    drawing: UnifiedDrawingModel,
    rule_ids: List[str],
    *,
    job_id: str = "",
    job_label: str = "",
    model_profile: dict | None = None,
) -> ReviewReport:
    """调用 audit-model-service POST /v1/audit/run，返回 ReviewReport。"""
    base = cfg.audit_model_base_url.rstrip("/")
    url = f"{base}/v1/audit/run"
    log = job_logger(
        __name__,
        job_id=job_id or None,
        job_label=job_label or None,
        stage="audit",
    )
    payload = {
        "job_id": job_id,
        "job_label": job_label,
        "unified_drawing": drawing.to_dict(),
        "rule_ids": list(rule_ids),
    }
    if model_profile:
        payload["model_profile"] = model_profile
        mp_name = (model_profile.get("config_name") or model_profile.get("config_id") or "")
        vlm = model_profile.get("vlm") or {}
        log.info(
            "请求 audit-model-service %s rules=%d profile=%s vlm=%s",
            url,
            len(rule_ids),
            mp_name,
            vlm.get("model_name") or "",
        )
    else:
        log.info("请求 audit-model-service %s rules=%d", url, len(rule_ids))
    try:
        r = requests.post(url, json=payload, timeout=cfg.audit_model_timeout_sec)
    except requests.RequestException as e:
        raise AuditModelServiceError(f"audit-model-service 不可达: {e}") from e

    if r.status_code >= 400:
        detail = r.text[:500]
        try:
            detail = r.json().get("detail", detail)
        except Exception:
            pass
        raise AuditModelServiceError(f"audit-model-service HTTP {r.status_code}: {detail}")

    data = r.json()
    report = ReviewReport.from_dict(data)
    log.info("audit-model-service 返回 overall=%s", report.overall_status)
    return report
