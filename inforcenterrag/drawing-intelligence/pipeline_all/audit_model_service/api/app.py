"""[SERVICE-SHELL][SHARED-DATA] audit-model-service FastAPI。

薄封装 AuditDispatcher；核心逻辑在 audit_model_service.audit。
rules_dir 与 gateway 共用 drawing_review_service/data/rules/。
对外 /v1/audit/run；gateway 代理为 audit_model_client（enabled=true）。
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

from drawing_review_service.logging.job_context import setup_job_logging
from audit_model_service.config import load_config
from audit_model_service.runner import run_audit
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

app = FastAPI(title="audit-model-service", version="0.1.0")
register_license_exception_handler(app)


class AuditRunRequest(BaseModel):
    job_id: str = ""
    job_label: str = ""
    unified_drawing: Dict[str, Any]
    rule_ids: List[str] = Field(..., min_length=1)
    # 评测 Run 绑定的 LLM/VLM 覆盖（可选）
    model_profile: Optional[Dict[str, Any]] = None


@app.get("/health")
def health() -> Dict[str, str]:
    return {"status": "ok", "service": "audit-model-service"}


@app.post("/v1/admin/reload-config")
def admin_reload_config() -> Dict[str, Any]:
    """[SERVICE-SHELL] 热加载 shared.local 后的 LLM/VLM，供量化控制台一键生效。"""
    global _cfg
    _cfg = load_config()
    return {
        "ok": True,
        "llm": {"provider": _cfg.llm_provider, "model_name": _cfg.llm_model_name, "api_base_url": _cfg.llm_api_base_url},
        "vlm": {"provider": _cfg.vlm_provider, "model_name": _cfg.vlm_model_name, "api_base_url": _cfg.vlm_api_base_url},
    }


@app.post("/v1/audit/run", dependencies=[Depends(require_license)])
async def audit_run(body: AuditRunRequest) -> Dict[str, Any]:
    try:
        # model_profile 预留：当前仍用进程内 _cfg（由 reload-config 更新）
        return await asyncio.to_thread(
            run_audit,
            _cfg,
            body.unified_drawing,
            list(body.rule_ids),
            job_id=body.job_id,
            job_label=body.job_label,
        )
    except Exception as e:
        stdlib_logging.getLogger(__name__).exception("审核失败: %s", e)
        raise HTTPException(status_code=500, detail=str(e)) from e
