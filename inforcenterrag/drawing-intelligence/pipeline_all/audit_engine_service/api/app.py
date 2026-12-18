"""[SERVICE-SHELL] audit-engine-service FastAPI。

结构化规则代码审核；对外 /v1/audit/run，与 audit-model 请求形态对齐。
"""

from __future__ import annotations

import asyncio
import importlib
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from audit_engine_service.config import load_config
from audit_engine_service.runner import run_audit_from_registry
from drawing_review_service.logging.job_context import job_logger, setup_job_logging
from pipeline_shared.license_guard import register_license_exception_handler, require_license

stdlib_logging = importlib.import_module("logging")

_cfg = load_config()
setup_job_logging(
    level=_cfg.log_level,
    log_file=_cfg.log_file,
    console=_cfg.log_console,
    retention_days=_cfg.log_rotation_retention_days,
    max_bytes=_cfg.log_rotation_max_bytes,
    backup_count=_cfg.log_rotation_backup_count,
    datefmt=_cfg.log_datefmt,
)
stdlib_logging.getLogger(__name__).info(
    "audit-engine-service 日志就绪 log_file=%s console=%s",
    _cfg.log_file,
    _cfg.log_console,
)

# 预热 schema 单例（指向本服务 config）
from audit_engine_service.audit.schema_index import get_audit_schema_index
from audit_engine_service.audit.text_schema_index import get_text_audit_schema_index

get_audit_schema_index(_cfg.drawing_audit_schema, reload=True)
get_text_audit_schema_index(_cfg.text_audit_schema, reload=True)

app = FastAPI(title="audit-engine-service", version="0.1.0")
register_license_exception_handler(app)


class AuditRunRequest(BaseModel):
    job_id: str = ""
    job_label: str = ""
    unified_drawing: Dict[str, Any]
    rule_ids: List[str] = Field(..., min_length=1)
    page_1based: Optional[int] = None
    field_library: Dict[str, Any] = Field(default_factory=dict)


@app.get("/health")
def health() -> Dict[str, str]:
    return {"status": "ok", "service": "audit-engine-service"}


@app.get("/v1/rule-editor/schema")
def drawing_rule_editor_schema() -> Dict[str, Any]:
    """绘图区规则编辑器 Schema（由 drawing_audit_parameter_schema.yaml 导出）。"""
    try:
        index = get_audit_schema_index(_cfg.drawing_audit_schema, reload=False)
        return index.rule_editor_config()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"加载绘图区审核 schema 失败: {e}") from e


@app.get("/v1/rule-editor/schema/version")
def drawing_rule_editor_schema_version() -> Dict[str, str]:
    try:
        index = get_audit_schema_index(_cfg.drawing_audit_schema, reload=False)
        return {"version": str(index.rule_editor_config().get("meta", {}).get("version") or "")}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.get("/v1/rule-editor/text-schema")
def text_rule_editor_schema() -> Dict[str, Any]:
    """文本区规则编辑器 Schema（由 text_audit_parameter_schema.yaml 导出）。"""
    try:
        index = get_text_audit_schema_index(_cfg.text_audit_schema, reload=False)
        return index.rule_editor_config()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"加载文本区审核 schema 失败: {e}") from e


@app.post("/v1/audit/run", dependencies=[Depends(require_license)])
async def audit_run(body: AuditRunRequest) -> Dict[str, Any]:
    log = job_logger(
        __name__,
        job_id=body.job_id or None,
        job_label=body.job_label or None,
        stage="audit-engine",
    )
    try:
        page = int(body.page_1based or 1)
        ann_n = len((body.unified_drawing or {}).get("annotations") or [])
        log.info(
            "收到代码审核请求 rules=%d annotations=%d page=%s",
            len(body.rule_ids),
            ann_n,
            page,
        )
        report = await asyncio.to_thread(
            run_audit_from_registry,
            _cfg,
            body.unified_drawing,
            list(body.rule_ids),
            job_id=body.job_id,
            job_label=body.job_label,
            page_1based=page,
            field_library=body.field_library or {},
        )
        log.info(
            "代码审核请求完成 overall=%s summary=%s",
            report.get("overall_status"),
            report.get("summary"),
        )
        return report
    except Exception as e:
        log.exception("代码审核失败: %s", e)
        raise HTTPException(status_code=500, detail=str(e)) from e
