"""图纸智能审核 FastAPI 服务。"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

_SERVICE_ROOT = Path(__file__).resolve().parents[1]
_PIPELINE_ALL = _SERVICE_ROOT.parent
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from drawing_review_service.config import load_config
from drawing_review_service.jobs.manager import JobManager
from drawing_review_service.logging.job_context import setup_job_logging_from_config
from drawing_review_service.models.annotation_targets import (
    load_attribute_catalog,
    list_all_annotation_targets,
    list_annotation_attributes,
    list_detection_classes,
    list_legacy_detection_aliases,
)
from drawing_review_service.models.schemas import (
    ANNOTATION_CLASS_LABELS,
    KNOWN_ANNOTATION_CLASSES,
    TEXT_AREA_LABELS,
    TEXT_AREA_TARGETS,
    FewShotExample,
    RuleType,
)
from drawing_review_service.parse.dimension_client import (
    client_from_review_config,
)
from drawing_review_service.path_compat import normalize_api_paths, resolve_serve_path
from drawing_review_service.parse.summary import build_parse_summary
from drawing_review_service.parse.text_parse_status import assess_text_parse_outcome, load_merged_sources_errors
from drawing_review_service.report.display_labels import ExportLabelContext
from drawing_review_service.report.export import attachment_content_disposition, build_report_export_rows, build_report_xlsx, report_export_filename
from drawing_review_service.report.task_export import build_task_export_xlsx, task_export_filename
from drawing_review_service.rules.export import build_rules_xlsx
from drawing_review_service.rules.package_transfer import (
    PackageTransferError,
    commit_package_import,
    build_package_export_zip,
    preview_package_import,
)
from drawing_review_service.rules.packages import RulePackageStore
from drawing_review_service.rules.registry import RuleRegistry
from drawing_review_service.standards.manager import StandardManager
from drawing_review_service.template_config.manager import TemplateConfigManager
from drawing_review_service.style_config.manager import StyleConfigManager
from pipeline_shared.license_guard import register_license_exception_handler
from drawing_review_service.auth.middleware import AuthMiddleware
from drawing_review_service.auth.job_access import (
    bypass_job_ownership,
    filter_jobs_for_user,
    job_creator_from_request,
    job_id_from_serve_path,
    require_job_access,
    session_user,
    user_can_access_job,
)
from drawing_review_service.auth.routes import create_auth_router
from drawing_review_service.recognition.public_access import public_file_allowed
from drawing_review_service.recognition.routes import router as recognize_router
from drawing_review_service.auth.session import SessionStore
from drawing_review_service.auth.settings import load_auth_settings

logger = logging.getLogger(__name__)

app = FastAPI(title="工程图纸智能审核服务", version="0.2.0")
register_license_exception_handler(app)

_rule_editor_schema_cache: Optional[Dict[str, Any]] = None


def _rule_editor_schema_stats(schema: Dict[str, Any]) -> tuple[int, int, str]:
    types = schema.get("dimensionTypes") or []
    if not isinstance(types, list):
        types = []
    editable = [
        t for t in types
        if isinstance(t, dict) and t.get("rule_editor_supported") is not False and (t.get("parameters") or [])
    ]
    version = str((schema.get("meta") or {}).get("version") or "")
    return len(types), len(editable), version


def _fetch_rule_editor_schema(*, refresh: bool = False) -> Dict[str, Any]:
    global _rule_editor_schema_cache
    if _rule_editor_schema_cache is not None and not refresh:
        return _rule_editor_schema_cache

    from drawing_review_service.audit.audit_engine_client import (
        AuditEngineServiceError,
        fetch_drawing_rule_editor_schema,
    )

    try:
        schema = fetch_drawing_rule_editor_schema(_cfg)
    except AuditEngineServiceError as e:
        logger.warning("规则编辑器 Schema 未加载（audit-engine）: %s", e)
        return {"dimensionTypes": [], "ruleEditor": {}}
    except Exception:
        logger.exception("规则编辑器 Schema 加载异常")
        return {"dimensionTypes": [], "ruleEditor": {}}

    _rule_editor_schema_cache = schema
    total, editable, version = _rule_editor_schema_stats(schema)
    logger.info(
        "规则编辑器 Schema 已加载 source=audit-engine dimensionTypes=%d editable=%d version=%s",
        total,
        editable,
        version or "-",
    )
    return schema

_cfg = load_config()
client_from_review_config(_cfg)
_registry = RuleRegistry(_cfg.rules_dir)
_packages = RulePackageStore(_cfg.rules_dir)
_jobs = JobManager(_cfg)
# Docker / 远程启用时不在 gateway 进程内实例化重依赖 Manager（走 HTTP client）
_standards = None if getattr(_cfg, "standard_service_enabled", False) else StandardManager(_cfg)
_template_config = None if getattr(_cfg, "config_schema_enabled", False) else TemplateConfigManager(_cfg)
_style_config = None if getattr(_cfg, "config_schema_enabled", False) else StyleConfigManager(_cfg)


def _path_compat_kwargs() -> Dict[str, Path]:
    return {"data_dir": _cfg.data_dir.resolve(), "pipeline_root": _PIPELINE_ALL.resolve()}


def _normalize_paths(payload: Any) -> Any:
    return normalize_api_paths(payload, **_path_compat_kwargs())


_WEB_DIR = _SERVICE_ROOT / "web"
if (_WEB_DIR / "static").is_dir():
    app.mount("/static", StaticFiles(directory=str(_WEB_DIR / "static")), name="static")

_auth_settings = load_auth_settings(redis_url=_cfg.redis_url)
_session_store = SessionStore(_auth_settings)
app.add_middleware(
    AuthMiddleware,
    settings=_auth_settings,
    session_store=_session_store,
)
app.include_router(
    create_auth_router(
        settings=_auth_settings,
        session_store=_session_store,
        web_dir=_WEB_DIR,
    )
)
if _cfg.recognition_enabled:
    app.include_router(recognize_router)


class RuleCreateRequest(BaseModel):
    name: str
    rule_type: Optional[str] = Field(
        default=None,
        description="TEXT_AREA 或 KNOWN_ANNOTATION；结构化规则可省略，由 review_area 推导",
    )
    target_area_or_class: Optional[str] = None
    audit_prompt: str = ""
    severity: str = "WARNING"
    enabled: bool = True
    package_id: str = "all_rules"
    package_ids: Optional[List[str]] = None
    drawing_formats: List[str] = Field(default_factory=lambda: ["PDF"])
    rule_source: str = "industry_standard"
    modification_suggestion: str = ""
    review_area: Optional[str] = None
    text_audit_grain: str = Field(
        default="area",
        description="审核层级：area=整区（空块仍送审）；item=按条目（空块 SKIP；文本支持 title_block/bom/revisions）",
    )
    property: str = Field(
        default="",
        description="标题栏 item 受审字段：__all__=全部属性，或具体 label（与结构化 conditions.property 同形）",
    )
    rule_category: str = Field(
        default="natural_language",
        description="natural_language | structured",
    )
    conditions: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="结构化规则条件列表",
    )
    annotation_type: Optional[Dict[str, Any]] = Field(
        default=None,
        description="自然语言规则可选子类型 {id,label_zh,value,parentField}",
    )


class RuleUpdateRequest(BaseModel):
    name: Optional[str] = None
    rule_type: Optional[str] = None
    audit_prompt: Optional[str] = None
    target_area_or_class: Optional[str] = None
    enabled: Optional[bool] = None
    severity: Optional[str] = None
    package_id: Optional[str] = None
    package_ids: Optional[List[str]] = None
    drawing_formats: Optional[List[str]] = None
    rule_source: Optional[str] = None
    modification_suggestion: Optional[str] = None
    review_area: Optional[str] = None
    text_audit_grain: Optional[str] = None
    property: Optional[str] = None
    rule_category: Optional[str] = None
    conditions: Optional[List[Dict[str, Any]]] = None
    annotation_type: Optional[Dict[str, Any]] = None


class RuleMoveToPackageRequest(BaseModel):
    rule_ids: List[str]
    package_id: str


class RuleAddToPackagesRequest(BaseModel):
    rule_ids: List[str]
    package_ids: List[str]
    keep_in_current_packages: bool = True
    current_package_id: Optional[str] = None


class RuleRemoveFromPackageRequest(BaseModel):
    rule_ids: List[str]
    package_id: str


class RuleSaveAsCopyRequest(BaseModel):
    source_rule_id: str
    name: Optional[str] = None
    rule_type: Optional[str] = None
    audit_prompt: Optional[str] = None
    target_area_or_class: Optional[str] = None
    enabled: Optional[bool] = None
    severity: Optional[str] = None
    package_ids: Optional[List[str]] = None
    package_id: Optional[str] = None
    drawing_formats: Optional[List[str]] = None
    rule_source: Optional[str] = None
    modification_suggestion: Optional[str] = None
    review_area: Optional[str] = None
    text_audit_grain: Optional[str] = None
    property: Optional[str] = None
    rule_category: Optional[str] = None
    conditions: Optional[List[Dict[str, Any]]] = None
    annotation_type: Optional[Dict[str, Any]] = None


class RuleCopyToPackageRequest(BaseModel):
    """复制规则到目标包（深拷贝，原规则保留）。"""

    rule_ids: List[str]
    package_id: str
    # True：保留原名称（「添加已有规则」）；False：名称追加「（副本）」（「复制规则」）
    keep_name: bool = False


class RulePackageCreateRequest(BaseModel):
    name: str


class RulePackageRenameRequest(BaseModel):
    name: str


class RulePackageReorderRequest(BaseModel):
    package_ids: List[str]


class RuleReorderRequest(BaseModel):
    package_id: str = "all_rules"
    rule_ids: List[str]


class JobBatchDeleteRequest(BaseModel):
    job_ids: List[str]


class RuleBatchDeleteRequest(BaseModel):
    rule_ids: List[str]


class ExampleDescriptionUpdateRequest(BaseModel):
    kind: str = Field(..., description="reference、positive 或 negative")
    index: int = Field(..., ge=0)
    description: str = ""


class StandardPublishRequest(BaseModel):
    draft_ids: List[str]
    package_id: Optional[str] = "all_rules"


class StandardPublishPrecheckRequest(BaseModel):
    draft_ids: List[str]
    package_id: Optional[str] = "all_rules"


class StandardDraftUpdateRequest(BaseModel):
    name: Optional[str] = None
    audit_prompt: Optional[str] = None
    rule_type: Optional[str] = None
    target_area_or_class: Optional[str] = None
    severity: Optional[str] = None
    text_audit_grain: Optional[str] = None
    property: Optional[str] = None
    drawing_formats: Optional[List[str]] = None
    modification_suggestion: Optional[str] = None


class TemplateFieldsUpdateRequest(BaseModel):
    area: str = Field(..., description="title_block | bom | revisions")
    fields: Optional[List[str]] = None
    add_field: Optional[str] = None
    clear: bool = False
    severity: Optional[str] = None


class StyleFontWriteRequest(BaseModel):
    name: str = Field(..., description="字体名称（审核直接比对）")


class StyleFontUpdateRequest(BaseModel):
    name: Optional[str] = None


class StyleColorWriteRequest(BaseModel):
    color: str = Field(..., description="#RRGGBB 或 r=255,g=0,b=0")


class StyleColorUpdateRequest(BaseModel):
    color: Optional[str] = None


class JobRerunRequest(BaseModel):
    rule_ids: Optional[List[str]] = None
    package_ids: Optional[List[str]] = None


class JobCreateRequest(BaseModel):
    image_path: str
    rule_ids: List[str]
    pages: Optional[str] = None
    # 显式解析轨：["text"] / ["annotation"] / ["text","annotation"]；缺省=旧行为（单轨预跑另一轨）
    parse_tracks: Optional[List[str]] = None
    source_filename: str = ""
    task_name: str = ""
    # ui=人工；eval=8091 评测（列表默认隐藏）
    origin: str = "ui"


class JobAuditFromTextRequest(BaseModel):
    """评测台真值送审：用 GT-E 文本四块替换解析结果后只跑审核。"""
    image_path: str
    rule_ids: List[str]
    text_areas: Dict[str, Any] = Field(default_factory=dict)
    pages: Optional[str] = None
    source_filename: str = ""
    task_name: str = ""
    origin: str = "eval"


class JobAuditFromAnnotationsRequest(BaseModel):
    """评测台标注真值送审：注入 annotations 后只跑审核。"""
    image_path: str
    rule_ids: List[str]
    annotations: List[Dict[str, Any]] = Field(default_factory=list)
    pages: Optional[str] = None
    materialize_crops: bool = True
    source_filename: str = ""
    task_name: str = ""
    origin: str = "eval"


class JobItemResponse(BaseModel):
    job_id: str
    status: str
    overall_status: Optional[str] = None
    error_message: str = ""
    page_1based: int = 1
    total_pages: int = 1
    source_filename: str = ""
    parse_status: Dict[str, Any] = Field(default_factory=dict)
    audit_status: Dict[str, Any] = Field(default_factory=dict)


class JobCreateResponse(BaseModel):
    job_id: Optional[str] = None
    status: Optional[str] = None
    overall_status: Optional[str] = None
    error_message: str = ""
    jobs: List[JobItemResponse] = Field(default_factory=list)
    batch_id: str = ""


def _job_to_item(job) -> JobItemResponse:
    return JobItemResponse(
        job_id=job.job_id,
        status=job.status.value,
        overall_status=job.report.overall_status if job.report else None,
        error_message=job.error_message,
        page_1based=job.page_1based,
        total_pages=job.total_pages,
        source_filename=job.source_filename,
        parse_status=job.parse_status.to_dict(),
        audit_status=job.audit_status.to_dict() if getattr(job, "audit_status", None) else {},
    )


def _jobs_response(jobs: list) -> JobCreateResponse:
    items = [_job_to_item(j) for j in jobs]
    if len(items) == 1:
        j = items[0]
        return JobCreateResponse(
            job_id=j.job_id,
            status=j.status,
            overall_status=j.overall_status,
            error_message=j.error_message,
            jobs=items,
            batch_id=jobs[0].batch_id if jobs else "",
        )
    return JobCreateResponse(jobs=items, batch_id=jobs[0].batch_id if jobs else "")


@app.on_event("startup")
def _startup() -> None:
    setup_job_logging_from_config(_cfg)
    _cfg.data_dir.mkdir(parents=True, exist_ok=True)
    _cfg.log_file.parent.mkdir(parents=True, exist_ok=True)
    logger.info(
        "审核服务启动 data_dir=%s dimension_service=%s log_file=%s queue=%s",
        _cfg.data_dir,
        _cfg.dimension_service_base_url,
        _cfg.log_file,
        "ARQ" if _cfg.queue_enabled and _cfg.redis_url else "sync",
    )
    try:
        n = len(load_attribute_catalog())
        logger.info("属性池已加载 count=%d", n)
    except Exception:
        logger.warning("启动时预加载属性池失败，将在首次请求时重试", exc_info=True)
    try:
        _fetch_rule_editor_schema(refresh=True)
    except Exception:
        logger.warning("启动时预加载规则编辑器 Schema 异常", exc_info=True)

    def _warm_ui_jobs_list() -> None:
        try:
            t0 = time.time()
            n = len(_jobs.list_jobs(include_eval=False))
            logger.info("已预热 UI 任务列表 count=%d elapsed=%.2fs", n, time.time() - t0)
        except Exception:
            logger.warning("预热 UI 任务列表失败", exc_info=True)

    threading.Thread(target=_warm_ui_jobs_list, name="warm-ui-jobs", daemon=True).start()


@app.get("/health")
def health() -> Dict[str, str]:
    return {"status": "ok"}


@app.get("/recognize_agent/{recognition_id}/", response_class=HTMLResponse)
def recognize_agent_page(recognition_id: str) -> HTMLResponse:
    from drawing_review_service.recognition.public_access import normalize_recognition_id

    rid = normalize_recognition_id(recognition_id)
    if not rid:
        raise HTTPException(status_code=404, detail="无效识图任务 ID")
    if not _cfg.recognition_enabled:
        raise HTTPException(status_code=404, detail="识图未启用")
    html_path = _WEB_DIR / "parse_agent.html"
    if not html_path.is_file():
        raise HTTPException(status_code=404, detail="前端未找到")
    html = html_path.read_text(encoding="utf-8")
    html = html.replace("__JOB_ID__", rid)
    return HTMLResponse(html)


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    html_path = _WEB_DIR / "index.html"
    if not html_path.is_file():
        raise HTTPException(status_code=404, detail="前端未找到")
    return HTMLResponse(html_path.read_text(encoding="utf-8"))


@app.get("/api/meta")
def meta() -> Dict[str, Any]:
    return {
        "text_areas": [{"id": k, "label": TEXT_AREA_LABELS[k]} for k in sorted(TEXT_AREA_TARGETS)],
        "annotation_classes": list_detection_classes(),
        "annotation_attributes": list_annotation_attributes(),
        "annotation_targets": list_all_annotation_targets(),
        "legacy_detection_aliases": list_legacy_detection_aliases(),
        "rule_types": [
            {"id": RuleType.TEXT_AREA.value, "label": "文本区域审核"},
            {"id": RuleType.KNOWN_ANNOTATION.value, "label": "标注信息审核"},
        ],
        "supported_upload": {
            "image_extensions": [".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"],
            "pdf": True,
            "pages_spec_help": "PDF 页码：默认第1页；all=全部页；1,3-5=指定页",
        },
        "ui": {
            "report_rerun_enabled": bool((_cfg.raw.get("ui") or {}).get("report_rerun_enabled", False)),
            # 默认 true：保持预检→结构化；false 时前端改为跳过预检/结构化
            "nl_rule_preflight_to_structured_enabled": bool(
                (_cfg.raw.get("ui") or {}).get("nl_rule_preflight_to_structured_enabled", True)
            ),
            # 默认 true：须智能理解后才能存 NL；false 时录入后可直接保存
            "nl_rule_smart_validate_enabled": bool(
                (_cfg.raw.get("ui") or {}).get("nl_rule_smart_validate_enabled", True)
            ),
            "nl_overlap_semantic_enabled": bool(
                (_cfg.raw.get("nl_overlap") or {}).get(
                    "semantic_enabled",
                    (_cfg.raw.get("ui") or {}).get("nl_overlap_semantic_enabled", False),
                )
            ),
        },
    }


@app.get("/api/rule-editor/schema")
def rule_editor_schema() -> Dict[str, Any]:
    """规则编辑器 Schema（权威：audit-engine drawing_audit_parameter_schema.yaml）。"""
    try:
        return _fetch_rule_editor_schema()
    except Exception:
        logger.exception("获取规则编辑器 Schema 异常")
        return {"dimensionTypes": [], "ruleEditor": {}}


@app.get("/api/text-rule-editor/schema")
def text_rule_editor_schema() -> Dict[str, Any]:
    """文本区结构化规则编辑器 schema（权威：audit-engine text_audit_parameter_schema.yaml）。"""
    try:
        from drawing_review_service.audit.audit_engine_client import (
            AuditEngineServiceError,
            fetch_text_rule_editor_schema,
        )

        cfg = fetch_text_rule_editor_schema(_cfg)
        return {"ok": True, **cfg}
    except AuditEngineServiceError as e:
        logger.warning("文本区规则 schema 加载失败: %s", e)
        raise HTTPException(status_code=500, detail=str(e)) from e
    except Exception as e:
        logger.exception("文本区规则 schema 异常")
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.get("/api/rules/schema")
def rules_data_model_schema() -> Dict[str, Any]:
    """规则数据模型（审查区域、录入约束等）。"""
    try:
        from drawing_review_service.rules.rule_model_schema import rule_model_api_payload

        drawing = _fetch_rule_editor_schema()
        ver = str((drawing.get("meta") or {}).get("version") or "")
        return rule_model_api_payload(audit_schema_version=ver)
    except (FileNotFoundError, RuntimeError) as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


class NlRuleTextRequest(BaseModel):
    text: str = ""
    review_area: str = ""
    dimension_type_id: Optional[str] = None
    dimensionType: Optional[str] = None
    annotation_type: Optional[Dict[str, Any]] = None
    preferred_annotation_type: Optional[Dict[str, Any]] = None
    preflight: Optional[Dict[str, Any]] = None
    parse_context: Optional[Dict[str, Any]] = None
    text_audit_grain: str = "area"
    property: str = Field(default="", description="item 粒度下的限定字段（与保存规则一致）")
    text_audit_property: Optional[str] = None


class NlRuleOverlapCheckRequest(BaseModel):
    """规则重复/冲突预检（不落库；仅同规则包内）。

    支持自然语言与结构化：结构化传 ``conditions``，后端用
    ``conditions[0].natural_language`` 作为可比对正文。
    """

    name: str = ""
    audit_prompt: str = ""
    text: str = ""  # 与 audit_prompt 二选一，兼容预检入参
    review_area: str = ""
    target_area_or_class: Optional[str] = None
    rule_type: Optional[str] = None
    text_audit_grain: str = "area"
    property: str = ""
    package_id: str = "all_rules"
    package_ids: Optional[List[str]] = None
    drawing_formats: List[str] = Field(default_factory=lambda: ["PDF"])
    annotation_type: Optional[Dict[str, Any]] = None
    rule_category: str = "natural_language"
    conditions: Optional[List[Dict[str, Any]]] = None
    exclude_rule_id: Optional[str] = None
    # 默认含未启用：弹窗需区分「已启用 / 未启用」
    enabled_only: bool = False
    same_package_only: bool = True
    # 默认不跳过「全部规则」：只比 package_id=all_rules 的规则
    skip_all_rules_package: bool = False


def _nl_dimension_type_id(req: NlRuleTextRequest) -> str:
    return str(req.dimension_type_id or req.dimensionType or "").strip()


def _nl_text_audit_property(req: NlRuleTextRequest) -> str:
    return str(req.text_audit_property or req.property or "").strip()


def _nl_annotation_type(req: NlRuleTextRequest) -> Optional[Dict[str, Any]]:
    raw = req.preferred_annotation_type if isinstance(req.preferred_annotation_type, dict) else None
    if not raw:
        raw = req.annotation_type if isinstance(req.annotation_type, dict) else None
    if not isinstance(raw, dict):
        return None
    value = str(raw.get("value") or "").strip()
    label = str(raw.get("label_zh") or "").strip()
    if not value and not label:
        return None
    return {
        "id": str(raw.get("id") or ""),
        "label_zh": label,
        "value": value,
        "parentField": str(raw.get("parentField") or ""),
    }


def _template_config_url_for_parse() -> str:
    # field_library 会优先走 DI client；URL 仅作兜底
    return "http://127.0.0.1:8080/api/template-config"


def _nl_rule_text_snippet(text: str, *, limit: int = 120) -> str:
    s = " ".join(str(text or "").split())
    if len(s) <= limit:
        return s
    return f"{s[: limit - 3]}..."


def _log_nl_rule_begin(phase: str, *, review_area: str, text: str, dimension_type_id: str = "") -> None:
    logger.info(
        "nl_rule_parse 开始 phase=%s review_area=%s dimension_type_id=%s text_len=%d snippet=%s",
        phase,
        review_area or "-",
        dimension_type_id or "-",
        len(text or ""),
        _nl_rule_text_snippet(text),
    )


def _log_nl_rule_runtime_error(
    phase: str,
    *,
    review_area: str,
    text: str,
    dimension_type_id: str,
    exc: RuntimeError,
) -> None:
    logger.warning(
        "nl_rule_parse 失败 phase=%s review_area=%s dimension_type_id=%s text_len=%d snippet=%s error=%s",
        phase,
        review_area or "-",
        dimension_type_id or "-",
        len(text or ""),
        _nl_rule_text_snippet(text),
        exc,
    )


@app.post("/api/rules/preflight-natural-language")
def preflight_natural_language(req: NlRuleTextRequest) -> Dict[str, Any]:
    text = str(req.text or "").strip()
    review_area = str(req.review_area or "").strip()
    dimension_type_id = _nl_dimension_type_id(req)
    if not text:
        raise HTTPException(status_code=400, detail="请输入自然语言规则")
    if not review_area:
        raise HTTPException(status_code=400, detail="请先选择审查图纸区域")
    if review_area == "drawing_area" and not dimension_type_id:
        raise HTTPException(status_code=400, detail="请先选择目标类型")
    _log_nl_rule_begin("preflight", review_area=review_area, text=text, dimension_type_id=dimension_type_id)
    try:
        from drawing_review_service.rules.nl_rule_parse.field_library import area_label_zh
        from drawing_review_service.rules.nl_rule_parse.preflight import run_preflight

        drawing_cfg = _fetch_rule_editor_schema()
        preflight = run_preflight(
            text,
            review_area,
            area_label_zh=area_label_zh(review_area),
            dimension_types=drawing_cfg.get("dimensionTypes") or [],
            preferred_dimension_type_id=dimension_type_id or None,
            preferred_annotation_type=_nl_annotation_type(req),
            text_audit_grain=str(req.text_audit_grain or "area"),
            text_audit_property=_nl_text_audit_property(req),
        )
        logger.info(
            "nl_rule_parse 完成 phase=preflight review_area=%s passed=%s parse_mode=%s",
            review_area,
            preflight.get("passed"),
            preflight.get("parse_mode"),
        )
        return {"ok": True, "preflight": preflight, "review_area": review_area}
    except RuntimeError as e:
        _log_nl_rule_runtime_error(
            "preflight",
            review_area=review_area,
            text=text,
            dimension_type_id=dimension_type_id,
            exc=e,
        )
        raise HTTPException(status_code=502, detail=str(e)) from e
    except (FileNotFoundError, ValueError) as e:
        logger.warning(
            "nl_rule_parse 参数/配置错误 phase=preflight review_area=%s: %s",
            review_area,
            e,
        )
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.post("/api/rules/parse-natural-language")
def parse_natural_language_api(req: NlRuleTextRequest) -> Dict[str, Any]:
    text = str(req.text or "").strip()
    review_area = str(req.review_area or "").strip()
    dimension_type_id = _nl_dimension_type_id(req)
    client_preflight = req.preflight if isinstance(req.preflight, dict) else None
    if not review_area:
        raise HTTPException(status_code=400, detail="请先选择审查图纸区域")
    if review_area == "drawing_area" and not dimension_type_id:
        raise HTTPException(status_code=400, detail="请先选择目标类型")
    _log_nl_rule_begin("parse", review_area=review_area, text=text, dimension_type_id=dimension_type_id)
    try:
        from drawing_review_service.rules.nl_rule_parse import parse_natural_language
        from drawing_review_service.rules.text_schema_index import get_text_audit_schema_index

        text_index = get_text_audit_schema_index()
        drawing_cfg = _fetch_rule_editor_schema()
        result = parse_natural_language(
            text,
            review_area=review_area,
            dimension_types=drawing_cfg.get("dimensionTypes") or [],
            operators=(drawing_cfg.get("ruleEditor") or {}).get("operators") or [],
            text_schema_doc=text_index.doc,
            template_config_url=_template_config_url_for_parse(),
            dimension_type_id=dimension_type_id or None,
            preflight=client_preflight,
            text_audit_grain=str(req.text_audit_grain or "area"),
            text_audit_property=_nl_text_audit_property(req),
        )
        logger.info(
            "nl_rule_parse 完成 phase=parse review_area=%s status=%s reason=%s",
            review_area,
            result.get("status"),
            _nl_rule_text_snippet(str(result.get("reason") or ""), limit=200),
        )
        return {"ok": True, **result}
    except RuntimeError as e:
        _log_nl_rule_runtime_error(
            "parse",
            review_area=review_area,
            text=text,
            dimension_type_id=dimension_type_id,
            exc=e,
        )
        raise HTTPException(status_code=502, detail=str(e)) from e
    except (FileNotFoundError, ValueError) as e:
        logger.warning(
            "nl_rule_parse 业务错误 phase=parse review_area=%s: %s",
            review_area,
            e,
        )
        raise HTTPException(status_code=500, detail=str(e)) from e
    except Exception:
        logger.exception(
            "nl_rule_parse 未预期异常 phase=parse review_area=%s dimension_type_id=%s text_len=%d",
            review_area,
            dimension_type_id or "-",
            len(text or ""),
        )
        raise


@app.post("/api/rules/smart-validate")
def smart_validate_natural_language_api(req: NlRuleTextRequest) -> Dict[str, Any]:
    text = str(req.text or "").strip()
    review_area = str(req.review_area or "").strip()
    dimension_type_id = _nl_dimension_type_id(req)
    parse_context = req.parse_context if isinstance(req.parse_context, dict) else None
    if not text:
        raise HTTPException(status_code=400, detail="请输入自然语言规则")
    if not review_area:
        raise HTTPException(status_code=400, detail="请先选择审查图纸区域")
    if review_area == "drawing_area" and not dimension_type_id:
        raise HTTPException(status_code=400, detail="请先选择目标类型")
    _log_nl_rule_begin("smart_validate", review_area=review_area, text=text, dimension_type_id=dimension_type_id)
    try:
        from drawing_review_service.rules.nl_rule_parse import smart_validate_natural_language

        result = smart_validate_natural_language(
            text,
            review_area=review_area,
            parse_context=parse_context,
            dimension_type_id=dimension_type_id or None,
        )
        return {"ok": True, **result}
    except RuntimeError as e:
        _log_nl_rule_runtime_error(
            "smart_validate",
            review_area=review_area,
            text=text,
            dimension_type_id=dimension_type_id,
            exc=e,
        )
        raise HTTPException(status_code=502, detail=str(e)) from e
    except (FileNotFoundError, ValueError) as e:
        logger.warning(
            "nl_rule_parse 参数/配置错误 phase=smart_validate review_area=%s: %s",
            review_area,
            e,
        )
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.post("/api/rules/check-nl-overlap")
def check_nl_rule_overlap_api(req: NlRuleOverlapCheckRequest) -> Dict[str, Any]:
    """规则重复/冲突提示（不落库、不拦截）。

    自然语言与结构化均支持：统一抽取判定逻辑正文后做字面 + 可选语义比对
    （``nl_overlap.semantic_enabled`` → 分批 LLM 判 same/overlap/conflict）。
    """
    from drawing_review_service.rules.nl_overlap import check_nl_rule_overlap

    review_area = str(req.review_area or "").strip()
    target = str(req.target_area_or_class or "").strip() or review_area
    prompt = str(req.audit_prompt or req.text or "").strip()
    category = str(req.rule_category or "natural_language").strip().lower() or "natural_language"
    conditions = [dict(x) for x in (req.conditions or []) if isinstance(x, dict)]
    if not review_area and not target:
        # 结构化可从 conditions[0].area / dimensionType 推断
        if conditions:
            c0 = conditions[0]
            review_area = str(c0.get("area") or "").strip()
            dim = c0.get("dimensionType")
            if isinstance(dim, dict):
                target = str(dim.get("id") or "").strip()
            else:
                target = str(dim or "").strip()
            if not review_area and target:
                review_area = "drawing_area"
        if not review_area and not target:
            raise HTTPException(status_code=400, detail="请先选择审查图纸区域")
    rule_type = str(req.rule_type or "").strip()
    if not rule_type:
        rule_type = "KNOWN_ANNOTATION" if (review_area == "drawing_area" or target) else "TEXT_AREA"
    candidate: Dict[str, Any] = {
        "name": req.name,
        "audit_prompt": prompt,
        "review_area": review_area or target,
        "target_area_or_class": target or review_area,
        "rule_type": rule_type,
        "text_audit_grain": req.text_audit_grain or "area",
        "property": req.property or "",
        "package_id": req.package_id or "all_rules",
        "package_ids": list(req.package_ids or []),
        "drawing_formats": list(req.drawing_formats or ["PDF"]),
        "annotation_type": req.annotation_type,
        "rule_category": category,
    }
    if not candidate["package_ids"]:
        from drawing_review_service.models.package_membership import normalize_package_ids

        candidate["package_ids"] = normalize_package_ids(None, legacy_single=candidate["package_id"])
    if category == "structured":
        candidate["conditions"] = conditions
    existing = _registry.list_rules(enabled_only=bool(req.enabled_only), include_deleted=False)
    return check_nl_rule_overlap(
        candidate,
        existing,
        exclude_rule_id=req.exclude_rule_id,
        enabled_only=bool(req.enabled_only),
        same_package_only=bool(req.same_package_only),
        skip_all_rules_package=bool(req.skip_all_rules_package),
        semantic_settings=_cfg.raw,
    )


@app.get("/api/rule-packages")
def list_rule_packages() -> List[Dict[str, Any]]:
    return _packages.list_packages()


@app.post("/api/rule-packages")
def create_rule_package(req: RulePackageCreateRequest) -> Dict[str, Any]:
    try:
        return _packages.create_package(req.name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.put("/api/rule-packages/reorder")
def reorder_rule_packages(req: RulePackageReorderRequest) -> List[Dict[str, Any]]:
    """须注册在 ``/{package_id}`` 之前，避免 reorder 被当成 package_id。"""
    try:
        return _packages.reorder_packages(list(req.package_ids or []))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.post("/api/rule-packages/import/preview")
async def preview_import_rule_package(
    file: UploadFile = File(...),
    on_rule_id_conflict: str = Form("link"),
) -> Dict[str, Any]:
    """规则包导入预检（不落库）。须注册在 ``/{package_id}`` 之前。"""
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="请上传规则包 zip 文件")
    try:
        return preview_package_import(
            _registry,
            _packages,
            content,
            on_rule_id_conflict=on_rule_id_conflict,
        )
    except PackageTransferError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.post("/api/rule-packages/import")
async def import_rule_package(
    file: UploadFile = File(...),
    on_rule_id_conflict: str = Form("link"),
) -> Dict[str, Any]:
    """确认导入规则包（仅写入 _local）。须注册在 ``/{package_id}`` 之前。"""
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="请上传规则包 zip 文件")
    try:
        return commit_package_import(
            _registry,
            _packages,
            content,
            on_rule_id_conflict=on_rule_id_conflict,
        )
    except PackageTransferError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.get("/api/rule-packages/{package_id}/export")
def export_rule_package(package_id: str) -> Response:
    """导出单个规则包为 zip（含规则 JSON 与例图）。"""
    try:
        content, filename = build_package_export_zip(_registry, _packages, package_id)
    except PackageTransferError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return Response(
        content=content,
        media_type="application/zip",
        headers={"Content-Disposition": attachment_content_disposition(filename)},
    )


@app.put("/api/rule-packages/{package_id}")
def rename_rule_package(package_id: str, req: RulePackageRenameRequest) -> Dict[str, Any]:
    try:
        return _packages.rename_package(package_id, req.name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.delete("/api/rule-packages/{package_id}")
def delete_rule_package(package_id: str) -> Dict[str, Any]:
    try:
        from drawing_review_service.models.package_membership import rule_belongs_to_package

        rule_ids = [
            r.rule_id
            for r in _registry.list_rules()
            if rule_belongs_to_package(r.package_ids, package_id)
        ]
        if rule_ids:
            _registry.remove_rules_from_package(rule_ids, package_id=package_id)
        _packages.delete_package(package_id)
        return {"ok": True, "detached_rules": len(rule_ids)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.get("/api/rules")
def list_rules() -> List[Dict[str, Any]]:
    # 默认按「全部规则」视图顺序返回，前端按包再套用各自顺序
    return _normalize_paths([r.to_dict() for r in _registry.list_rules_ordered("all_rules")])


@app.get("/api/rules/order")
def get_rule_orders() -> Dict[str, Any]:
    return {"by_package": _registry.get_rule_orders()}


@app.put("/api/rules/reorder")
def reorder_rules(req: RuleReorderRequest) -> Dict[str, Any]:
    """须注册在 ``/api/rules/{rule_id}`` 之前，避免 reorder 被当成 rule_id。"""
    try:
        orders = _registry.reorder_rules(req.package_id or "all_rules", list(req.rule_ids or []))
        return {"by_package": orders}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.get("/api/rules/export")
def export_rules() -> Response:
    """导出全部审核规则为 Excel。"""
    rules = _registry.list_rules()
    if not rules:
        raise HTTPException(status_code=400, detail="暂无规则可导出")
    content = build_rules_xlsx(rules)
    filename = "审核规则.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": attachment_content_disposition(filename)},
    )


@app.post("/api/rules")
def create_rule(req: RuleCreateRequest) -> Dict[str, Any]:
    category = str(req.rule_category or "natural_language").strip().lower()
    try:
        if category == "structured":
            review_area = str(req.review_area or req.target_area_or_class or "").strip()
            if not review_area:
                raise ValueError("结构化规则请选择审查图纸区域")
            rule = _registry.create_structured_rule(
                name=req.name,
                review_area=review_area,
                conditions=list(req.conditions or []),
                severity=req.severity,
                package_id=req.package_id,
                package_ids=list(req.package_ids or []) or None,
                drawing_formats=req.drawing_formats,
                rule_source=req.rule_source,
                modification_suggestion=req.modification_suggestion,
                text_audit_grain=str(req.text_audit_grain or "area"),
            )
        else:
            if not req.rule_type:
                raise ValueError("自然语言规则需要 rule_type")
            if not req.target_area_or_class:
                raise ValueError("自然语言规则需要 target_area_or_class")
            try:
                rt = RuleType(req.rule_type)
            except ValueError as e:
                raise HTTPException(status_code=400, detail=f"无效 rule_type: {req.rule_type}") from e
            rule = _registry.create_rule(
                name=req.name,
                rule_type=rt,
                target_area_or_class=req.target_area_or_class,
                audit_prompt=req.audit_prompt,
                severity=req.severity,
                package_id=req.package_id,
                package_ids=list(req.package_ids or []) or None,
                drawing_formats=req.drawing_formats,
                rule_source=req.rule_source,
                modification_suggestion=req.modification_suggestion,
                text_audit_grain=str(req.text_audit_grain or "area"),
                annotation_type=req.annotation_type,
                property=str(req.property or ""),
            )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    rule.enabled = req.enabled
    return _normalize_paths(_registry.save_rule(rule).to_dict())


@app.put("/api/rules/{rule_id}")
def update_rule(rule_id: str, req: RuleUpdateRequest) -> Dict[str, Any]:
    rule = _registry.get_rule(rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="规则不存在")
    data = rule.to_dict()
    dumped = req.model_dump(exclude_unset=True)
    for k, v in dumped.items():
        if k == "annotation_type":
            if isinstance(v, dict) and str(v.get("value") or "").strip():
                data["annotation_type"] = {
                    "id": str(v.get("id") or ""),
                    "label_zh": str(v.get("label_zh") or ""),
                    "value": str(v.get("value") or "").strip(),
                    "parentField": str(v.get("parentField") or ""),
                }
            else:
                data.pop("annotation_type", None)
            continue
        if v is None:
            continue
        data[k] = v
    data.pop("batch_size", None)
    data.pop("audit_conditions", None)
    data.pop("review_scope", None)
    from drawing_review_service.models.rule_model import rule_from_dict
    from drawing_review_service.models.schemas import utc_now_iso

    data["updated_at"] = utc_now_iso()
    updated = rule_from_dict(data)
    updated.rule_id = rule_id
    try:
        return _normalize_paths(_registry.save_rule(updated).to_dict())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.delete("/api/rules/{rule_id}")
def delete_rule(rule_id: str) -> Dict[str, bool]:
    if not _registry.delete_rule(rule_id):
        raise HTTPException(status_code=404, detail="规则不存在")
    return {"deleted": True}


@app.post("/api/rules/move-to-package")
def move_rules_to_package(req: RuleMoveToPackageRequest) -> Dict[str, Any]:
    if not req.rule_ids:
        raise HTTPException(status_code=400, detail="rule_ids 不能为空")
    if _packages.get_package(req.package_id) is None:
        raise HTTPException(status_code=404, detail="目标规则包不存在")
    try:
        moved = _registry.move_rules_to_package(req.rule_ids, package_id=req.package_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"moved": moved, "package_id": req.package_id}


@app.post("/api/rules/copy-to-package")
def copy_rules_to_package(req: RuleCopyToPackageRequest) -> Dict[str, Any]:
    """将选中规则深拷贝到目标规则包（新 rule_id；原规则不动；few-shot 图一并复制）。"""
    if not req.rule_ids:
        raise HTTPException(status_code=400, detail="rule_ids 不能为空")
    if _packages.get_package(req.package_id) is None:
        raise HTTPException(status_code=404, detail="目标规则包不存在")
    try:
        result = _registry.copy_rules_to_package(
            req.rule_ids, package_id=req.package_id, keep_name=bool(req.keep_name)
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {**result, "package_id": req.package_id}


@app.post("/api/rules/add-to-packages")
def add_rules_to_packages(req: RuleAddToPackagesRequest) -> Dict[str, Any]:
    if not req.rule_ids:
        raise HTTPException(status_code=400, detail="rule_ids 不能为空")
    if not req.package_ids:
        raise HTTPException(status_code=400, detail="package_ids 不能为空")
    for pid in req.package_ids:
        if pid != "all_rules" and _packages.get_package(pid) is None:
            raise HTTPException(status_code=404, detail=f"规则包不存在: {pid}")
    remove_from: List[str] = []
    cur = str(req.current_package_id or "").strip()
    if cur and cur != "all_rules" and not req.keep_in_current_packages:
        remove_from = [cur]
    try:
        changed = _registry.add_rules_to_packages(
            req.rule_ids,
            package_ids=list(req.package_ids),
            remove_from_packages=remove_from,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"changed": changed, "package_ids": list(req.package_ids)}


@app.post("/api/rules/remove-from-package")
def remove_rules_from_package(req: RuleRemoveFromPackageRequest) -> Dict[str, Any]:
    if not req.rule_ids:
        raise HTTPException(status_code=400, detail="rule_ids 不能为空")
    if not req.package_id or req.package_id == "all_rules":
        raise HTTPException(status_code=400, detail="请指定具体规则包")
    try:
        removed = _registry.remove_rules_from_package(req.rule_ids, package_id=req.package_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"removed": removed, "package_id": req.package_id}


@app.post("/api/rules/save-as-copy")
def save_rule_as_copy(req: RuleSaveAsCopyRequest) -> Dict[str, Any]:
    from drawing_review_service.models.rule_model import rule_from_dict
    from drawing_review_service.models.package_membership import normalize_package_ids

    source = _registry.get_rule(req.source_rule_id)
    if source is None:
        raise HTTPException(status_code=404, detail="源规则不存在")
    data = source.to_dict()
    dumped = req.model_dump(exclude_unset=True)
    dumped.pop("source_rule_id", None)
    for k, v in dumped.items():
        if k == "annotation_type":
            if isinstance(v, dict) and str(v.get("value") or "").strip():
                data["annotation_type"] = v
            else:
                data.pop("annotation_type", None)
            continue
        if k == "name":
            data["name"] = str(v or "").strip()
            continue
        if v is None:
            continue
        data[k] = v
    # 另存为新规则：仅归属请求指定的规则包，不继承源规则的多包关系
    if req.package_ids is not None:
        data["package_ids"] = normalize_package_ids(req.package_ids)
    elif req.package_id:
        data["package_ids"] = normalize_package_ids(None, legacy_single=req.package_id)
    else:
        data["package_ids"] = normalize_package_ids(["all_rules"])
    try:
        saved = _registry.fork_rule_from_payload(req.source_rule_id, data)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return _normalize_paths(saved.to_dict())


@app.post("/api/rules/batch-delete")
def batch_delete_rules(req: RuleBatchDeleteRequest) -> Dict[str, Any]:
    if not req.rule_ids:
        raise HTTPException(status_code=400, detail="rule_ids 不能为空")
    deleted = 0
    missing: List[str] = []
    for rid in req.rule_ids:
        if _registry.delete_rule(rid):
            deleted += 1
        else:
            missing.append(rid)
    return {"deleted": deleted, "count": deleted, "missing": missing}


@app.post("/api/rules/{rule_id}/examples")
async def upload_example(
    rule_id: str,
    kind: str = Form(...),
    description: str = Form(""),
    file: UploadFile = File(...),
) -> Dict[str, Any]:
    if kind not in ("reference", "positive", "negative"):
        raise HTTPException(status_code=400, detail="kind 须为 reference、positive 或 negative")
    rule = _registry.get_rule(rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="规则不存在")
    content = await file.read()
    fname = file.filename or f"{uuid.uuid4().hex}.png"
    path = _registry.store_example_image(rule_id, kind=kind, filename=fname, content=content)
    ex = FewShotExample(img_path=path, description=description)
    rule.few_shot_examples.setdefault(kind, []).append(ex)
    _registry.save_rule(rule)
    return _normalize_paths({"img_path": path, "description": description, "kind": kind})


@app.delete("/api/rules/{rule_id}/examples")
def delete_example(rule_id: str, kind: str, index: int) -> Dict[str, Any]:
    if kind not in ("reference", "positive", "negative"):
        raise HTTPException(status_code=400, detail="kind 须为 reference、positive 或 negative")
    try:
        rule = _registry.delete_example(rule_id, kind=kind, index=index)
    except KeyError:
        raise HTTPException(status_code=404, detail="规则不存在") from None
    except IndexError:
        raise HTTPException(status_code=404, detail="示例不存在") from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return _normalize_paths(rule.to_dict())


@app.patch("/api/rules/{rule_id}/examples")
def update_example_description(rule_id: str, req: ExampleDescriptionUpdateRequest) -> Dict[str, Any]:
    if req.kind not in ("reference", "positive", "negative"):
        raise HTTPException(status_code=400, detail="kind 须为 reference、positive 或 negative")
    try:
        rule = _registry.update_example_description(
            rule_id,
            kind=req.kind,
            index=req.index,
            description=req.description,
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="规则不存在") from None
    except IndexError:
        raise HTTPException(status_code=404, detail="示例不存在") from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return _normalize_paths(rule.to_dict())


@app.post("/api/upload/inspect")
async def inspect_upload(file: UploadFile = File(...)) -> Dict[str, Any]:
    """上传文件并返回媒体类型与 PDF 页数（供页码选择）。"""
    content = await file.read()
    fname = file.filename or "upload"
    return _jobs.stage_upload(content, fname)


@app.post("/api/upload/inspect-batch")
async def inspect_upload_batch(files: List[UploadFile] = File(...)) -> Dict[str, Any]:
    """批量上传图纸并返回文件清单（多图 / 多 PDF / 文件夹）。"""
    if not files:
        raise HTTPException(status_code=400, detail="至少上传一个文件")
    items = [(await f.read(), f.filename or "upload") for f in files]
    try:
        return _jobs.stage_upload_batch(items)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.put("/api/upload/prt-groups")
async def save_prt_groups(
    batch_upload_id: str = Form(...),
    prt_groups: str = Form(...),
    prt_excluded_file_indices: str = Form("[]"),
) -> Dict[str, Any]:
    """保存用户编辑后的 PRT 分组。"""
    try:
        groups = json.loads(prt_groups or "[]")
        if not isinstance(groups, list):
            raise ValueError
    except ValueError as e:
        raise HTTPException(status_code=400, detail="prt_groups 须为 JSON 数组") from e
    excluded: List[int] = []
    try:
        raw_ex = json.loads(prt_excluded_file_indices or "[]")
        if isinstance(raw_ex, list):
            excluded = [int(x) for x in raw_ex if isinstance(x, int) or str(x).strip().lstrip("-").isdigit()]
    except ValueError:
        excluded = []
    try:
        return _jobs.save_prt_groups(batch_upload_id, groups, excluded_indices=excluded)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@app.post("/api/upload/batch/{batch_upload_id}/append")
async def append_batch_upload_file(
    batch_upload_id: str,
    file: UploadFile = File(...),
) -> Dict[str, Any]:
    """向已有批量暂存追加文件（如补充上传 3D 模型）。"""
    content = await file.read()
    fname = file.filename or "upload"
    try:
        return _jobs.append_staged_file(batch_upload_id, content, fname)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


def _is_eval_job(job) -> bool:
    """评测台创建的 Job：默认不出现在 8080 任务列表。

    识别规则（任一命中即为评测任务）：
    - ``origin == eval``
    - ``task_name`` / ``display_name`` 以 ``eval:`` 开头（含历史误标 origin=ui 的泄漏任务）
    - 源路径落在 ``eval/datasets``（含无 task_name 的遗留任务）
    """
    origin = str(getattr(job, "origin", "") or "").strip().lower()
    if origin == "eval":
        return True
    tn = str(getattr(job, "task_name", "") or "").strip()
    dn = str(getattr(job, "display_name", "") or "").strip()
    if tn.startswith("eval:") or dn.startswith("eval:"):
        return True
    sp = str(getattr(job, "source_path", "") or getattr(job, "image_path", "") or "").replace("\\", "/")
    fn = str(getattr(job, "source_filename", "") or "")
    if "/eval/datasets/" in sp:
        return True
    if fn in ("source.png", "source.jpg", "source.jpeg", "source.webp") and not tn and "/eval/" in sp:
        return True
    return False


@app.get("/api/jobs")
def list_jobs(request: Request, include_eval: bool = False) -> List[Dict[str, Any]]:
    """历史任务 / 审核报告列表。默认隐藏 8091 评测 Run 创建的 Job（include_eval=1 可看全量）。"""
    bypass = bypass_job_ownership(request, _auth_settings)
    user = session_user(request)
    rows = []
    for j in filter_jobs_for_user(
        _jobs.list_jobs(include_eval=include_eval),
        user,
        settings=_auth_settings,
        is_eval_job_fn=_is_eval_job,
        bypass_ownership=bypass,
    ):
        if not include_eval and _is_eval_job(j):
            continue
        rows.append(
            {
                "job_id": j.job_id,
                "task_name": j.task_name,
                "display_name": j.display_name,
                "image_path": j.image_path,
                "source_filename": j.source_filename,
                "media_type": j.media_type,
                "page_1based": j.page_1based,
                "total_pages": j.total_pages,
                "batch_id": j.batch_id,
                "origin": getattr(j, "origin", None) or ("eval" if _is_eval_job(j) else "ui"),
                "status": j.status.value,
                "rule_ids": list(j.rule_ids or []),
                "package_ids": list(j.package_ids or []),
                "parse_status": j.parse_status.to_dict(),
                "audit_status": j.audit_status.to_dict() if getattr(j, "audit_status", None) else {},
                "overall_status": j.report.overall_status if j.report else None,
                "has_parse": j.drawing is not None,
                "has_parse_cache": _jobs.has_parse_cache(j),
                "created_by_user_id": j.created_by_user_id,
                "created_by_user_code": j.created_by_user_code,
                "created_by_user_name": j.created_by_user_name,
                "created_at": j.created_at,
            }
        )
    return _normalize_paths(rows)


@app.get("/api/jobs/progress")
def jobs_progress(request: Request, ids: str = "") -> List[Dict[str, Any]]:
    """批量进度轻量查询（仅状态字段，供新建任务进度板轮询）。

    ids: 逗号分隔 job_id；须注册在 ``/api/jobs/{job_id}`` 之前，避免被当成 job_id。
    """
    id_list = [x.strip() for x in str(ids or "").split(",") if x.strip()]
    if not id_list:
        return []
    if len(id_list) > 200:
        raise HTTPException(status_code=400, detail="一次最多查询 200 个任务")
    rows: List[Dict[str, Any]] = []
    for job_id in id_list:
        try:
            job = require_job_access(
                request, job_id, jobs=_jobs, settings=_auth_settings, is_eval_job_fn=_is_eval_job
            )
        except HTTPException:
            continue
        fr = getattr(job, "friendly_reminder", None)
        rows.append(
            {
                "job_id": job.job_id,
                "source_filename": job.source_filename,
                "status": job.status.value,
                "parse_status": job.parse_status.to_dict(),
                "audit_status": job.audit_status.to_dict() if getattr(job, "audit_status", None) else {},
                "friendly_reminder": fr.to_dict() if fr is not None else {"status": "skipped"},
                "overall_status": job.report.overall_status if job.report else None,
                "error_message": job.error_message or "",
            }
        )
    return rows


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str, request: Request) -> Dict[str, Any]:
    job = require_job_access(
        request, job_id, jobs=_jobs, settings=_auth_settings, is_eval_job_fn=_is_eval_job
    )
    return _normalize_paths(job.to_dict())


@app.get("/api/jobs/{job_id}/parse")
def get_job_parse(job_id: str, request: Request) -> Dict[str, Any]:
    """获取任务的解析结果摘要（文本四块 + 标注列表）。"""
    job = require_job_access(
        request, job_id, jobs=_jobs, settings=_auth_settings, is_eval_job_fn=_is_eval_job
    )

    parse_warnings = _parse_warnings_for_job(job)

    empty_text = {
        key: {"label": TEXT_AREA_LABELS[key], "count": 0, "items": [] if key != "technical_requirements" else []}
        for key in sorted(TEXT_AREA_TARGETS)
    }
    empty_ann = {"total": 0, "by_attribute": [], "items": []}

    if job.drawing is None:
        return {
            "job_id": job_id,
            "source_filename": job.source_filename,
            "task_name": job.task_name,
            "display_name": job.display_name,
            "page_1based": job.page_1based,
            "total_pages": job.total_pages,
            "media_type": job.media_type,
            "source_path": job.source_path or "",
            "image_path": job.image_path,
            "text_areas": empty_text,
            "annotations": empty_ann,
            "parse_status": job.parse_status.to_dict(),
            "parse_warnings": parse_warnings,
        }

    summary = build_parse_summary(job.drawing)
    summary["job_id"] = job_id
    summary["source_filename"] = job.source_filename
    summary["task_name"] = job.task_name
    summary["display_name"] = job.display_name
    summary["page_1based"] = job.page_1based
    summary["total_pages"] = job.total_pages
    summary["media_type"] = job.media_type
    summary["source_path"] = job.source_path or ""
    summary["image_path"] = job.drawing.image_path if job.drawing else job.image_path
    summary["parse_status"] = job.parse_status.to_dict()
    summary["audit_status"] = job.audit_status.to_dict() if getattr(job, "audit_status", None) else {}
    summary["parse_warnings"] = parse_warnings
    return _normalize_paths(summary)


def _parse_warnings_for_job(job) -> List[str]:
    warnings: List[str] = []
    if job.drawing is None:
        return warnings
    art = job.drawing.parse_artifacts or {}
    _, err = assess_text_parse_outcome(job.drawing.text_areas, art)
    if err:
        warnings.append(err)
    for src_err in load_merged_sources_errors(art):
        if src_err not in warnings and src_err not in (err or ""):
            warnings.append(src_err)
    return warnings[:5]


@app.get("/api/jobs/{job_id}/export-full")
def export_job_full(job_id: str, request: Request) -> Response:
    """导出任务全貌：各文件解析信息 + 审核明细（含规则详情）。"""
    require_job_access(
        request, job_id, jobs=_jobs, settings=_auth_settings, is_eval_job_fn=_is_eval_job
    )
    jobs = filter_jobs_for_user(
        _jobs.list_jobs_for_task(job_id),
        session_user(request),
        settings=_auth_settings,
        is_eval_job_fn=_is_eval_job,
        bypass_ownership=bypass_job_ownership(request, _auth_settings),
    )
    if not jobs:
        raise HTTPException(status_code=404, detail="任务不存在")
    has_content = any(j.drawing is not None or j.report is not None for j in jobs)
    if not has_content:
        raise HTTPException(status_code=400, detail="任务暂无可导出的解析或审核数据")
    content = build_task_export_xlsx(jobs, _registry)
    filename = task_export_filename(jobs)
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": attachment_content_disposition(filename)},
    )


@app.get("/api/jobs/{job_id}/report/export")
def export_job_report(job_id: str, request: Request) -> Response:
    """导出审核报告明细为 Excel（一行一条明细）。"""
    job = require_job_access(
        request, job_id, jobs=_jobs, settings=_auth_settings, is_eval_job_fn=_is_eval_job
    )
    if job.report is None:
        raise HTTPException(status_code=400, detail="暂无审核报告可导出")
    label_ctx = ExportLabelContext(_registry)
    rows = build_report_export_rows(job, label_ctx=label_ctx)
    if not rows:
        raise HTTPException(status_code=400, detail="报告无有效明细")
    content = build_report_xlsx(job, label_ctx=label_ctx)
    filename = report_export_filename(job, _packages)
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": attachment_content_disposition(filename)},
    )


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str, request: Request) -> Dict[str, bool]:
    require_job_access(
        request, job_id, jobs=_jobs, settings=_auth_settings, is_eval_job_fn=_is_eval_job
    )
    if not _jobs.delete_job(job_id):
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"deleted": True}


@app.post("/api/jobs/batch-delete")
def batch_delete_jobs(req: JobBatchDeleteRequest, request: Request) -> Dict[str, Any]:
    if not req.job_ids:
        raise HTTPException(status_code=400, detail="job_ids 不能为空")
    bypass = bypass_job_ownership(request, _auth_settings)
    user = session_user(request)
    allowed: List[str] = []
    for jid in req.job_ids:
        job = _jobs.get_job(jid)
        if job is None:
            continue
        if user_can_access_job(
            job,
            user,
            settings=_auth_settings,
            is_eval_job_fn=_is_eval_job,
            bypass_ownership=bypass,
        ):
            allowed.append(jid)
    return _jobs.delete_jobs(allowed)


@app.post("/api/jobs/{job_id}/rerun")
def rerun_job(job_id: str, req: JobRerunRequest, request: Request) -> Dict[str, Any]:
    """复用已存储的解析结果，重新执行审核（规则变更后可用）。"""
    require_job_access(
        request, job_id, jobs=_jobs, settings=_auth_settings, is_eval_job_fn=_is_eval_job
    )
    try:
        job = _jobs.rerun_audit(job_id, req.rule_ids, package_ids=req.package_ids)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return job.to_dict()


@app.post("/api/jobs/{job_id}/table-tag")
def table_tag_job(job_id: str, request: Request) -> Dict[str, Any]:
    """[GATEWAY] 旁路：复用 job 已有 crops，仅重跑 Stage4a 打标（不改 unified / 不触发审核）。

    供 Eval「单节点校验·打标」；转发 text-extract ``/v1/table-tag``。
    """
    require_job_access(
        request, job_id, jobs=_jobs, settings=_auth_settings, is_eval_job_fn=_is_eval_job
    )
    try:
        return _jobs.table_tag_for_job(job_id, write_stage4=False)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


class TableTagDirRequest(BaseModel):
    text_coord_dir: str = Field(..., min_length=1)
    write_stage4: bool = False
    job_id: str = ""
    job_label: str = ""


@app.post("/api/table-tag")
def table_tag_by_dir(req: TableTagDirRequest) -> Dict[str, Any]:
    """[GATEWAY] 旁路打标：直接指定 text_coord 目录（job 元数据已丢但 crops 仍在）。"""
    from drawing_review_service.parse.text_extract_client import (
        TextExtractServiceError,
        call_table_tag_service,
    )

    root = Path(req.text_coord_dir).expanduser()
    if not root.is_dir():
        raise HTTPException(status_code=400, detail=f"目录不存在: {req.text_coord_dir}")
    try:
        data = call_table_tag_service(
            _cfg,
            root,
            job_id=req.job_id or "table-tag-dir",
            job_label=req.job_label or "table-tag-dir",
            write_stage4=bool(req.write_stage4),
        )
    except TextExtractServiceError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e
    return data


class TableExtractDirRequest(BaseModel):
    text_coord_dir: str = Field(..., min_length=1)
    tags_by_crop: Dict[str, List[str]] = Field(default_factory=dict)
    job_id: str = ""
    job_label: str = ""


@app.post("/api/table-extract")
def table_extract_by_dir(req: TableExtractDirRequest) -> Dict[str, Any]:
    """[GATEWAY] 旁路结构化：预设 tags → OCR + Stage4b。"""
    from drawing_review_service.parse.text_extract_client import (
        TextExtractServiceError,
        call_table_extract_service,
    )

    root = Path(req.text_coord_dir).expanduser()
    if not root.is_dir():
        raise HTTPException(status_code=400, detail=f"目录不存在: {req.text_coord_dir}")
    try:
        data = call_table_extract_service(
            _cfg,
            root,
            tags_by_crop=req.tags_by_crop or {},
            job_id=req.job_id or "table-extract-dir",
            job_label=req.job_label or "table-extract-dir",
        )
    except TextExtractServiceError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e
    return data


@app.post("/api/jobs/{job_id}/clone-audit", response_model=JobCreateResponse)
def clone_audit_job(job_id: str, req: JobRerunRequest, request: Request) -> JobCreateResponse:
    """[GATEWAY] 克隆源 job 的解析缓存到新任务并只跑审核。

    供 Eval 同数据集换细规则包（标题栏→明细栏）复用解析；不改写源 job。
    """
    if not req.rule_ids:
        raise HTTPException(status_code=400, detail="rule_ids 不能为空")
    require_job_access(
        request, job_id, jobs=_jobs, settings=_auth_settings, is_eval_job_fn=_is_eval_job
    )
    try:
        job = _jobs.clone_parse_and_audit(
            job_id, req.rule_ids, created_by=job_creator_from_request(request)
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return _jobs_response([job])


@app.post("/api/jobs/audit-from-text", response_model=JobCreateResponse)
def audit_from_text_job(req: JobAuditFromTextRequest) -> JobCreateResponse:
    """[GATEWAY] 注入 text_areas（GT-E），跳过解析，只跑审核。

    供 Eval「真值送审」：不改写数据集真值；只产生新 job 的审核结论。
    """
    if not req.rule_ids:
        raise HTTPException(status_code=400, detail="rule_ids 不能为空")
    p = Path(req.image_path).expanduser()
    if not p.is_file():
        raise HTTPException(status_code=400, detail=f"文件不存在: {p}")
    try:
        jobs = _jobs.create_and_audit_from_text_areas(
            str(p),
            req.rule_ids,
            req.text_areas or {},
            pages_spec=req.pages,
            source_filename=str(req.source_filename or "").strip(),
            task_name=str(req.task_name or "").strip(),
            origin=str(req.origin or "eval").strip().lower() or "eval",
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return _jobs_response(jobs)


@app.post("/api/jobs/audit-from-annotations", response_model=JobCreateResponse)
def audit_from_annotations_job(req: JobAuditFromAnnotationsRequest) -> JobCreateResponse:
    """[GATEWAY] 注入标注真值，跳过解析，只跑审核。

    供 Eval「标注真值送审」：NL 规则走 VLM 切图；结构化规则走 vlm_json。
    """
    if not req.rule_ids:
        raise HTTPException(status_code=400, detail="rule_ids 不能为空")
    p = Path(req.image_path).expanduser()
    if not p.is_file():
        raise HTTPException(status_code=400, detail=f"文件不存在: {p}")
    try:
        jobs = _jobs.create_and_audit_from_annotations(
            str(p),
            req.rule_ids,
            list(req.annotations or []),
            pages_spec=req.pages,
            materialize_crops=bool(req.materialize_crops),
            source_filename=str(req.source_filename or "").strip(),
            task_name=str(req.task_name or "").strip(),
            origin=str(req.origin or "eval").strip().lower() or "eval",
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return _jobs_response(jobs)


@app.post("/api/jobs", response_model=JobCreateResponse)
def create_job(req: JobCreateRequest, request: Request) -> JobCreateResponse:
    p = Path(req.image_path).expanduser()
    if not p.is_file():
        raise HTTPException(status_code=400, detail=f"文件不存在: {p}")
    jobs = _jobs.create_and_run(
        str(p),
        req.rule_ids,
        pages_spec=req.pages,
        parse_tracks=req.parse_tracks,
        source_filename=str(req.source_filename or "").strip(),
        task_name=str(req.task_name or "").strip(),
        origin=str(req.origin or "ui").strip().lower() or "ui",
        created_by=job_creator_from_request(request),
    )
    return _jobs_response(jobs)


@app.post("/api/jobs/upload", response_model=JobCreateResponse)
async def create_job_upload(
    request: Request,
    file: UploadFile = File(...),
    rule_ids: str = Form(...),
    pages: str = Form("1"),
    task_name: str = Form(""),
) -> JobCreateResponse:
    try:
        ids = json.loads(rule_ids)
        if not isinstance(ids, list):
            raise ValueError
    except ValueError as e:
        raise HTTPException(status_code=400, detail="rule_ids 须为 JSON 数组字符串") from e

    content = await file.read()
    fname = file.filename or "upload"
    staged = _jobs.stage_upload(content, fname)
    jobs = _jobs.create_and_run_from_staged(
        staged["upload_id"],
        ids,
        pages_spec=pages or "1",
        task_name=task_name.strip(),
        created_by=job_creator_from_request(request),
    )
    return _jobs_response(jobs)


@app.post("/api/jobs/run", response_model=JobCreateResponse)
async def create_job_from_staged(
    request: Request,
    upload_id: str = Form(...),
    rule_ids: str = Form(...),
    pages: str = Form("1"),
    task_name: str = Form(""),
) -> JobCreateResponse:
    """使用已暂存的上传文件创建审核任务（推荐：先 inspect 再 run）。"""
    try:
        ids = json.loads(rule_ids)
        if not isinstance(ids, list):
            raise ValueError
    except ValueError as e:
        raise HTTPException(status_code=400, detail="rule_ids 须为 JSON 数组字符串") from e
    try:
        jobs = _jobs.create_and_run_from_staged(
            upload_id,
            ids,
            pages_spec=pages or "1",
            task_name=task_name.strip(),
            created_by=job_creator_from_request(request),
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    return _jobs_response(jobs)


@app.post("/api/jobs/parse-batch-group", response_model=JobCreateResponse)
async def parse_job_from_batch_group(
    request: Request,
    batch_upload_id: str = Form(...),
    prt_group: str = Form(...),
    rule_ids: str = Form(...),
    task_name: str = Form(""),
    shared_batch_id: str = Form(""),
    package_ids: str = Form("[]"),
) -> JobCreateResponse:
    """从 PRT 分组创建并解析单个审核任务。"""
    try:
        ids = json.loads(rule_ids)
        if not isinstance(ids, list):
            raise ValueError
    except ValueError as e:
        raise HTTPException(status_code=400, detail="rule_ids 须为 JSON 数组字符串") from e
    try:
        group = json.loads(prt_group or "{}")
        if not isinstance(group, dict):
            raise ValueError
    except ValueError as e:
        raise HTTPException(status_code=400, detail="prt_group 须为 JSON 对象") from e
    pkg_ids: List[str] = []
    try:
        raw_pkg = json.loads(package_ids or "[]")
        if isinstance(raw_pkg, list):
            pkg_ids = [str(x) for x in raw_pkg if str(x).strip()]
    except ValueError:
        pkg_ids = []
    try:
        jobs = _jobs.create_and_parse_batch_group(
            batch_upload_id,
            group,
            ids,
            task_name=task_name.strip(),
            shared_batch_id=shared_batch_id.strip(),
            package_ids=pkg_ids or None,
            created_by=job_creator_from_request(request),
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return _jobs_response(jobs)


@app.post("/api/jobs/parse-batch-file", response_model=JobCreateResponse)
async def parse_job_from_batch_file(
    request: Request,
    batch_upload_id: str = Form(...),
    file_index: int = Form(...),
    rule_ids: str = Form(...),
    pages: str = Form("1"),
    task_name: str = Form(""),
    shared_batch_id: str = Form(""),
    package_ids: str = Form("[]"),
) -> JobCreateResponse:
    """从批量暂存中按单个文件仅执行解析（供前端分步展示进度）。"""
    try:
        ids = json.loads(rule_ids)
        if not isinstance(ids, list):
            raise ValueError
    except ValueError as e:
        raise HTTPException(status_code=400, detail="rule_ids 须为 JSON 数组字符串") from e
    pkg_ids: List[str] = []
    try:
        raw_pkg = json.loads(package_ids or "[]")
        if isinstance(raw_pkg, list):
            pkg_ids = [str(x) for x in raw_pkg if str(x).strip()]
    except ValueError:
        pkg_ids = []
    try:
        jobs = _jobs.create_and_parse_batch_file(
            batch_upload_id,
            file_index,
            ids,
            pages_spec=pages or "1",
            task_name=task_name.strip(),
            shared_batch_id=shared_batch_id.strip(),
            package_ids=pkg_ids or None,
            created_by=job_creator_from_request(request),
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return _jobs_response(jobs)


@app.post("/api/jobs/run-batch-file", response_model=JobCreateResponse)
async def create_job_from_batch_file(
    request: Request,
    batch_upload_id: str = Form(...),
    file_index: int = Form(...),
    rule_ids: str = Form(...),
    pages: str = Form("1"),
    task_name: str = Form(""),
    shared_batch_id: str = Form(""),
    package_ids: str = Form("[]"),
) -> JobCreateResponse:
    """从批量暂存按文件创建任务并入队解析+审核（立即返回，供前端并行提交）。"""
    try:
        ids = json.loads(rule_ids)
        if not isinstance(ids, list):
            raise ValueError
    except ValueError as e:
        raise HTTPException(status_code=400, detail="rule_ids 须为 JSON 数组字符串") from e
    pkg_ids: List[str] = []
    try:
        raw_pkg = json.loads(package_ids or "[]")
        if isinstance(raw_pkg, list):
            pkg_ids = [str(x) for x in raw_pkg if str(x).strip()]
    except ValueError:
        pkg_ids = []
    try:
        jobs = await asyncio.to_thread(
            _jobs.create_and_run_batch_file,
            batch_upload_id,
            file_index,
            ids,
            pages_spec=pages or "1",
            task_name=task_name.strip(),
            shared_batch_id=shared_batch_id.strip(),
            package_ids=pkg_ids or None,
            created_by=job_creator_from_request(request),
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return _jobs_response(jobs)


@app.post("/api/jobs/run-batch-group", response_model=JobCreateResponse)
async def create_job_from_batch_group(
    request: Request,
    batch_upload_id: str = Form(...),
    prt_group: str = Form(...),
    rule_ids: str = Form(...),
    task_name: str = Form(""),
    shared_batch_id: str = Form(""),
    package_ids: str = Form("[]"),
) -> JobCreateResponse:
    """PRT 分组：创建任务并入队解析+审核（立即返回，供前端并行提交）。"""
    try:
        ids = json.loads(rule_ids)
        if not isinstance(ids, list):
            raise ValueError
    except ValueError as e:
        raise HTTPException(status_code=400, detail="rule_ids 须为 JSON 数组字符串") from e
    try:
        group = json.loads(prt_group or "{}")
        if not isinstance(group, dict):
            raise ValueError
    except ValueError as e:
        raise HTTPException(status_code=400, detail="prt_group 须为 JSON 对象") from e
    pkg_ids: List[str] = []
    try:
        raw_pkg = json.loads(package_ids or "[]")
        if isinstance(raw_pkg, list):
            pkg_ids = [str(x) for x in raw_pkg if str(x).strip()]
    except ValueError:
        pkg_ids = []
    try:
        jobs = await asyncio.to_thread(
            _jobs.create_and_run_batch_group,
            batch_upload_id,
            group,
            ids,
            task_name=task_name.strip(),
            shared_batch_id=shared_batch_id.strip(),
            package_ids=pkg_ids or None,
            created_by=job_creator_from_request(request),
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return _jobs_response(jobs)


@app.get("/api/standards")
def list_standards() -> List[Dict[str, Any]]:
    if _cfg.standard_service_enabled:
        from drawing_review_service.standards.client import StandardServiceError, list_standards as remote_list

        try:
            return _normalize_paths(remote_list(_cfg))
        except StandardServiceError as e:
            raise HTTPException(status_code=502, detail=str(e)) from e
    return _normalize_paths([_standards.summary_for_api(j) for j in _standards.list_standards()])


@app.get("/api/standards/{standard_id}")
def get_standard(standard_id: str) -> Dict[str, Any]:
    if _cfg.standard_service_enabled:
        from drawing_review_service.standards.client import StandardServiceError, get_standard as remote_get

        try:
            return _normalize_paths(remote_get(_cfg, standard_id))
        except StandardServiceError as e:
            status = 404 if "404" in str(e) else 502
            raise HTTPException(status_code=status, detail=str(e)) from e
    job = _standards.get_standard(standard_id)
    if job is None:
        raise HTTPException(status_code=404, detail="标准不存在")
    data = job.to_dict()
    data["summary"] = _standards.summary_for_api(job)
    return _normalize_paths(data)


@app.get("/api/standards/{standard_id}/slices")
def get_standard_slices(standard_id: str) -> Dict[str, Any]:
    if _cfg.standard_service_enabled:
        from drawing_review_service.standards.client import StandardServiceError, get_standard_slices as remote_slices

        try:
            return _normalize_paths(remote_slices(_cfg, standard_id))
        except StandardServiceError as e:
            status = 404 if "404" in str(e) else 502
            raise HTTPException(status_code=status, detail=str(e)) from e
    job = _standards.get_standard(standard_id)
    if job is None:
        raise HTTPException(status_code=404, detail="标准不存在")
    manifest = _standards.get_slices_manifest(standard_id)
    if manifest is None:
        return {
            "slices": [],
            "slice_count": 0,
            "status": job.status.value if hasattr(job.status, "value") else str(job.status),
            "ready": False,
            "message": "切片处理中，请稍候刷新",
        }
    manifest = dict(manifest)
    manifest["ready"] = True
    return _normalize_paths(manifest)


@app.get("/api/standards/{standard_id}/slices/{slice_id}/image")
def get_standard_slice_image(standard_id: str, slice_id: str):
    """分机友好：按 standard_id + slice_id 下载切片主图二进制。"""
    from fastapi.responses import FileResponse, StreamingResponse
    from standard_service.standards.manager import SliceImageError

    if _cfg.standard_service_enabled:
        from drawing_review_service.standards.client import (
            StandardServiceError,
            stream_standard_slice_image,
        )

        try:
            upstream = stream_standard_slice_image(_cfg, standard_id, slice_id)
        except StandardServiceError as e:
            sc = int(getattr(e, "status_code", 502) or 502)
            status = sc if 400 <= sc < 500 else 502
            raise HTTPException(status_code=status, detail=getattr(e, "detail", str(e))) from e

        media = upstream.headers.get("Content-Type") or "image/jpeg"
        disposition = upstream.headers.get("Content-Disposition") or (
            f'inline; filename="{slice_id}.jpg"'
        )

        def _iter_and_close():
            try:
                for chunk in upstream.iter_content(chunk_size=65536):
                    if chunk:
                        yield chunk
            finally:
                upstream.close()

        return StreamingResponse(
            _iter_and_close(),
            media_type=media,
            headers={"Content-Disposition": disposition},
        )

    try:
        path = _standards.get_slice_image_path(standard_id, slice_id)
    except SliceImageError as e:
        raise HTTPException(
            status_code=404,
            detail={
                "code": e.code,
                "message": e.message,
                "standard_id": standard_id,
                "slice_id": slice_id,
            },
        ) from e
    suffix = path.suffix.lower()
    media = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }.get(suffix, "application/octet-stream")
    return FileResponse(
        path,
        media_type=media,
        filename=path.name or f"{slice_id}.jpg",
        content_disposition_type="inline",
    )


@app.post("/api/standards/upload")
async def upload_standard(
    file: UploadFile = File(...),
    name: str = Form(""),
) -> Dict[str, Any]:
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="请上传 PDF 文件")
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="文件为空")
    if _cfg.standard_service_enabled:
        from drawing_review_service.standards.client import StandardServiceError, upload_standard as remote_upload

        try:
            return remote_upload(
                _cfg,
                filename=file.filename,
                content=content,
                display_name=name.strip(),
            )
        except StandardServiceError as e:
            status = 400 if "400" in str(e) else 502
            raise HTTPException(status_code=status, detail=str(e)) from e
    try:
        job = _standards.create_from_upload(file.filename, content, display_name=name.strip())
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return _standards.summary_for_api(job)


@app.put("/api/standards/{standard_id}/drafts/{draft_id}")
def update_standard_draft(
    standard_id: str,
    draft_id: str,
    req: StandardDraftUpdateRequest,
) -> Dict[str, Any]:
    if _cfg.standard_service_enabled:
        from drawing_review_service.standards.client import StandardServiceError, update_standard_draft as remote_update

        try:
            return remote_update(
                _cfg,
                standard_id,
                draft_id,
                req.model_dump(exclude_none=True),
            )
        except StandardServiceError as e:
            status = 404 if "404" in str(e) else 502
            raise HTTPException(status_code=status, detail=str(e)) from e
    try:
        draft = _standards.update_draft(
            standard_id,
            draft_id,
            **req.model_dump(exclude_none=True),
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    return draft.to_dict()


@app.delete("/api/standards/{standard_id}/drafts/{draft_id}")
def delete_standard_draft(standard_id: str, draft_id: str) -> Dict[str, bool]:
    if _cfg.standard_service_enabled:
        from drawing_review_service.standards.client import StandardServiceError, delete_standard_draft as remote_delete

        try:
            return remote_delete(_cfg, standard_id, draft_id)
        except StandardServiceError as e:
            status = 404 if "404" in str(e) else 502
            raise HTTPException(status_code=status, detail=str(e)) from e
    try:
        _standards.delete_draft(standard_id, draft_id)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    return {"deleted": True}


@app.post("/api/standards/{standard_id}/publish-precheck")
def publish_standard_drafts_precheck(
    standard_id: str, req: StandardPublishPrecheckRequest
) -> Dict[str, Any]:
    """发布前重复/冲突预检（不落库）：与规则中心同一套 check_nl_rule_overlap。

    依次检查每条草稿相对「目标规则包内已有规则 + 本批已检草稿」。
    """
    from drawing_review_service.rules.nl_overlap import check_nl_rule_overlap

    if not req.draft_ids:
        raise HTTPException(status_code=400, detail="draft_ids 不能为空")
    package_id = (req.package_id or "all_rules").strip() or "all_rules"
    if _packages.get_package(package_id) is None:
        raise HTTPException(status_code=400, detail=f"规则包不存在: {package_id}")

    if _cfg.standard_service_enabled:
        from drawing_review_service.standards.client import StandardServiceError, get_standard as remote_get

        try:
            job = remote_get(_cfg, standard_id)
        except StandardServiceError as e:
            status = 404 if "404" in str(e) else 502
            raise HTTPException(status_code=status, detail=str(e)) from e
    else:
        std = _standards.get_standard(standard_id)
        if std is None:
            raise HTTPException(status_code=404, detail="标准不存在")
        job = std.to_dict()

    drafts_by_id = {
        str(d.get("draft_id") or ""): d
        for d in (job.get("draft_rules") or [])
        if isinstance(d, dict) and d.get("draft_id")
    }
    existing = list(_registry.list_rules(enabled_only=False, include_deleted=False))
    peer_dicts: List[Dict[str, Any]] = []
    items: List[Dict[str, Any]] = []
    has_issues = False

    for draft_id in req.draft_ids:
        draft = drafts_by_id.get(str(draft_id))
        if draft is None:
            items.append(
                {
                    "draft_id": draft_id,
                    "name": draft_id,
                    "error": "草稿不存在或已发布",
                    "has_duplicates": False,
                    "has_conflicts": False,
                    "overlap": None,
                }
            )
            continue
        if str(draft.get("mapping_status") or "") == "published":
            items.append(
                {
                    "draft_id": draft_id,
                    "name": draft.get("name") or draft_id,
                    "error": "已发布",
                    "has_duplicates": False,
                    "has_conflicts": False,
                    "overlap": None,
                }
            )
            continue

        rule_type = str(draft.get("rule_type") or "TEXT_AREA").strip() or "TEXT_AREA"
        target = str(draft.get("target_area_or_class") or "").strip()
        review_area = "drawing_area" if rule_type == "KNOWN_ANNOTATION" else target
        formats = [str(x).strip() for x in (draft.get("drawing_formats") or []) if str(x).strip()]
        if not formats:
            formats = ["PDF"]
        grain = str(draft.get("text_audit_grain") or "area").strip().lower()
        if grain not in ("area", "item"):
            grain = "area"
        prop = str(draft.get("property") or "").strip() if grain == "item" else ""
        candidate: Dict[str, Any] = {
            "rule_id": f"draft:{draft_id}",
            "name": str(draft.get("name") or "").strip(),
            "audit_prompt": str(draft.get("audit_prompt") or "").strip(),
            "review_area": review_area or target,
            "target_area_or_class": target or review_area,
            "rule_type": rule_type,
            "text_audit_grain": grain,
            "property": prop,
            "package_id": package_id,
            "drawing_formats": formats,
            "rule_category": "natural_language",
            "enabled": True,
        }
        overlap = check_nl_rule_overlap(
            candidate,
            list(existing) + peer_dicts,
            enabled_only=False,
            same_package_only=True,
            skip_all_rules_package=False,
            semantic_settings=_cfg.raw,
        )
        dups = bool(overlap.get("has_duplicates") or overlap.get("duplicates"))
        confs = bool(overlap.get("has_conflicts") or overlap.get("conflicts"))
        if dups or confs:
            has_issues = True
        items.append(
            {
                "draft_id": draft_id,
                "name": candidate["name"] or draft_id,
                "has_duplicates": dups,
                "has_conflicts": confs,
                "overlap": overlap,
            }
        )
        peer_dicts.append(candidate)

    return {
        "ok": True,
        "package_id": package_id,
        "has_issues": has_issues,
        "items": items,
        "checked": len(items),
    }


@app.post("/api/standards/{standard_id}/publish")
def publish_standard_drafts(standard_id: str, req: StandardPublishRequest) -> Dict[str, Any]:
    if not req.draft_ids:
        raise HTTPException(status_code=400, detail="draft_ids 不能为空")
    package_id = (req.package_id or "all_rules").strip() or "all_rules"
    if _packages.get_package(package_id) is None:
        raise HTTPException(status_code=400, detail=f"规则包不存在: {package_id}")
    if _cfg.standard_service_enabled:
        from drawing_review_service.standards.client import StandardServiceError, publish_standard_drafts as remote_publish

        try:
            return remote_publish(_cfg, standard_id, req.draft_ids, package_id=package_id)
        except StandardServiceError as e:
            status = 404 if "404" in str(e) else 502
            raise HTTPException(status_code=status, detail=str(e)) from e
    try:
        return _standards.publish(
            standard_id, req.draft_ids, _registry, package_id=package_id
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


class StandardPublishStructuredRequest(BaseModel):
    draft_id: str
    package_id: Optional[str] = "all_rules"
    review_area: str
    conditions: List[Dict[str, Any]]


@app.post("/api/standards/{standard_id}/publish-structured")
def publish_standard_draft_structured(
    standard_id: str, req: StandardPublishStructuredRequest
) -> Dict[str, Any]:
    """单条草稿以结构化规则入库（需前端先完成预检/解析）。"""
    if not str(req.draft_id or "").strip():
        raise HTTPException(status_code=400, detail="draft_id 不能为空")
    if not req.conditions:
        raise HTTPException(status_code=400, detail="conditions 不能为空")
    package_id = (req.package_id or "all_rules").strip() or "all_rules"
    if _packages.get_package(package_id) is None:
        raise HTTPException(status_code=400, detail=f"规则包不存在: {package_id}")
    if _cfg.standard_service_enabled:
        from drawing_review_service.standards.client import (
            StandardServiceError,
            publish_standard_draft_structured as remote_pub_struct,
        )

        try:
            return remote_pub_struct(
                _cfg,
                standard_id,
                draft_id=req.draft_id.strip(),
                package_id=package_id,
                review_area=req.review_area,
                conditions=list(req.conditions),
            )
        except StandardServiceError as e:
            status = 404 if "404" in str(e) else 502
            raise HTTPException(status_code=status, detail=str(e)) from e
    try:
        return _standards.publish_structured(
            standard_id,
            req.draft_id.strip(),
            _registry,
            package_id=package_id,
            review_area=req.review_area,
            conditions=list(req.conditions),
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


class StandardResumeRequest(BaseModel):
    from_stage: Optional[str] = None


@app.post("/api/standards/{standard_id}/resume")
def resume_standard_pipeline(standard_id: str, req: StandardResumeRequest) -> Dict[str, Any]:
    """断点续跑：复用已有切片/候选，无需重新上传 PDF。"""
    if _cfg.standard_service_enabled:
        from drawing_review_service.standards.client import StandardServiceError, resume_standard as remote_resume

        try:
            return remote_resume(_cfg, standard_id, from_stage=req.from_stage)
        except StandardServiceError as e:
            detail = str(e)
            status = 404 if "404" in detail else 400 if "400" in detail else 502
            raise HTTPException(status_code=status, detail=detail) from e
    try:
        job = _standards.resume(standard_id, from_stage=req.from_stage)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return _standards.summary_for_api(job)


@app.delete("/api/standards/{standard_id}")
def delete_standard(standard_id: str) -> Dict[str, bool]:
    if _cfg.standard_service_enabled:
        from drawing_review_service.standards.client import StandardServiceError, delete_standard as remote_delete

        try:
            return remote_delete(_cfg, standard_id)
        except StandardServiceError as e:
            status = 404 if "404" in str(e) else 502
            raise HTTPException(status_code=status, detail=str(e)) from e
    if not _standards.delete_standard(standard_id):
        raise HTTPException(status_code=404, detail="标准不存在")
    return {"deleted": True}


@app.get("/api/template-config")
def get_template_config() -> Dict[str, Any]:
    if _cfg.config_schema_enabled:
        from drawing_review_service.template_config.client import ConfigSchemaServiceError, fetch_template_config

        try:
            return fetch_template_config(_cfg)
        except ConfigSchemaServiceError as e:
            raise HTTPException(status_code=502, detail=str(e)) from e
    return _template_config.api_payload()


@app.post("/api/template-config/upload")
async def upload_template_config(files: List[UploadFile] = File(...)) -> Dict[str, Any]:
    if not files:
        raise HTTPException(status_code=400, detail="请上传至少一个 PDF / 图片文件")
    from drawing_review_service.parse.input_resolver import IMAGE_EXTENSIONS

    allowed = {".pdf"} | {ext.lower() for ext in IMAGE_EXTENSIONS}
    batch: List[tuple[str, bytes]] = []
    for f in files:
        name = f.filename or ""
        suffix = Path(name).suffix.lower() if name else ""
        if not name or suffix not in allowed:
            raise HTTPException(
                status_code=400,
                detail=f"仅支持 PDF / 图片（{', '.join(sorted(allowed))}）: {name or '未知文件'}",
            )
        content = await f.read()
        if not content:
            raise HTTPException(status_code=400, detail=f"文件为空: {f.filename}")
        batch.append((f.filename, content))
    if _cfg.config_schema_enabled:
        from drawing_review_service.template_config.client import ConfigSchemaServiceError, upload_template_config as remote_upload

        try:
            return remote_upload(_cfg, batch)
        except ConfigSchemaServiceError as e:
            if "409" in str(e):
                raise HTTPException(status_code=409, detail=str(e)) from e
            if "400" in str(e):
                raise HTTPException(status_code=400, detail=str(e)) from e
            raise HTTPException(status_code=502, detail=str(e)) from e
    try:
        return _template_config.upload_templates(batch)
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.patch("/api/template-config/fields")
def update_template_fields(req: TemplateFieldsUpdateRequest) -> Dict[str, Any]:
    if _cfg.config_schema_enabled:
        from drawing_review_service.template_config.client import ConfigSchemaServiceError, update_template_fields as remote_update

        try:
            return remote_update(_cfg, req.model_dump(exclude_none=True))
        except ConfigSchemaServiceError as e:
            status = 400 if "400" in str(e) else 502
            raise HTTPException(status_code=status, detail=str(e)) from e
    try:
        return _template_config.update_fields(
            req.area,
            fields=req.fields,
            add_field=req.add_field,
            clear=req.clear,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.delete("/api/template-config/templates/{template_id}")
def delete_template_config_record(template_id: str) -> Dict[str, Any]:
    if _cfg.config_schema_enabled:
        from drawing_review_service.template_config.client import ConfigSchemaServiceError, delete_template_config as remote_delete

        try:
            return remote_delete(_cfg, template_id)
        except ConfigSchemaServiceError as e:
            status = 404 if "404" in str(e) else 502
            raise HTTPException(status_code=status, detail=str(e)) from e
    try:
        return _template_config.delete_template(template_id)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@app.get("/api/style-config")
def get_style_config() -> Dict[str, Any]:
    if _cfg.config_schema_enabled:
        from drawing_review_service.style_config.client import ConfigSchemaServiceError, fetch_style_config

        try:
            return fetch_style_config(_cfg)
        except ConfigSchemaServiceError as e:
            raise HTTPException(status_code=502, detail=str(e)) from e
    return _style_config.api_payload()


@app.post("/api/style-config/fonts")
def add_style_font(req: StyleFontWriteRequest) -> Dict[str, Any]:
    if _cfg.config_schema_enabled:
        from drawing_review_service.style_config.client import ConfigSchemaServiceError, add_style_font as remote_add

        try:
            return remote_add(_cfg, req.model_dump(exclude_none=True))
        except ConfigSchemaServiceError as e:
            status = 400 if "400" in str(e) else 502
            raise HTTPException(status_code=status, detail=str(e)) from e
    try:
        return _style_config.add_font(name=req.name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.patch("/api/style-config/fonts/{entry_id}")
def update_style_font(entry_id: str, req: StyleFontUpdateRequest) -> Dict[str, Any]:
    if _cfg.config_schema_enabled:
        from drawing_review_service.style_config.client import ConfigSchemaServiceError, update_style_font as remote_update

        try:
            return remote_update(_cfg, entry_id, req.model_dump(exclude_none=True))
        except ConfigSchemaServiceError as e:
            status = 404 if "404" in str(e) else 400 if "400" in str(e) else 502
            raise HTTPException(status_code=status, detail=str(e)) from e
    try:
        return _style_config.update_font(
            entry_id,
            name=req.name,
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.delete("/api/style-config/fonts/{entry_id}")
def delete_style_font(entry_id: str) -> Dict[str, Any]:
    if _cfg.config_schema_enabled:
        from drawing_review_service.style_config.client import ConfigSchemaServiceError, delete_style_font as remote_delete

        try:
            return remote_delete(_cfg, entry_id)
        except ConfigSchemaServiceError as e:
            status = 404 if "404" in str(e) else 502
            raise HTTPException(status_code=status, detail=str(e)) from e
    try:
        return _style_config.remove_font(entry_id)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@app.post("/api/style-config/colors")
def add_style_color(req: StyleColorWriteRequest) -> Dict[str, Any]:
    if _cfg.config_schema_enabled:
        from drawing_review_service.style_config.client import ConfigSchemaServiceError, add_style_color as remote_add

        try:
            return remote_add(_cfg, req.model_dump(exclude_none=True))
        except ConfigSchemaServiceError as e:
            status = 400 if "400" in str(e) else 502
            raise HTTPException(status_code=status, detail=str(e)) from e
    try:
        return _style_config.add_color(color=req.color)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.patch("/api/style-config/colors/{entry_id}")
def update_style_color(entry_id: str, req: StyleColorUpdateRequest) -> Dict[str, Any]:
    if _cfg.config_schema_enabled:
        from drawing_review_service.style_config.client import ConfigSchemaServiceError, update_style_color as remote_update

        try:
            return remote_update(_cfg, entry_id, req.model_dump(exclude_none=True))
        except ConfigSchemaServiceError as e:
            status = 404 if "404" in str(e) else 400 if "400" in str(e) else 502
            raise HTTPException(status_code=status, detail=str(e)) from e
    try:
        return _style_config.update_color(
            entry_id,
            color=req.color,
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.delete("/api/style-config/colors/{entry_id}")
def delete_style_color(entry_id: str) -> Dict[str, Any]:
    if _cfg.config_schema_enabled:
        from drawing_review_service.style_config.client import ConfigSchemaServiceError, delete_style_color as remote_delete

        try:
            return remote_delete(_cfg, entry_id)
        except ConfigSchemaServiceError as e:
            status = 404 if "404" in str(e) else 502
            raise HTTPException(status_code=status, detail=str(e)) from e
    try:
        return _style_config.remove_color(entry_id)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


def _resolve_serve_path(raw: str) -> Path:
    """解析 /api/files 路径；兼容 A/B 机、宿主机/容器不同绝对路径前缀。"""
    allowed_roots = [_cfg.data_dir.resolve(), _PIPELINE_ALL.resolve()]
    try:
        return resolve_serve_path(
            raw,
            allowed_roots=allowed_roots,
            **_path_compat_kwargs(),
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail="文件不存在") from e


@app.get("/api/files")
def serve_file(path: str, request: Request) -> FileResponse:
    """供前端展示图纸/切图（仅限 data 与 pipeline_all 目录下文件）。"""
    p = _resolve_serve_path(path)
    pub_rid = getattr(request.state, "recognition_public_id", None)
    if pub_rid and public_file_allowed(pub_rid, p):
        return FileResponse(str(p))
    jid = job_id_from_serve_path(path, jobs_dir=_cfg.jobs_dir)
    if jid and _auth_settings.enabled and not bypass_job_ownership(request, _auth_settings):
        require_job_access(
            request, jid, jobs=_jobs, settings=_auth_settings, is_eval_job_fn=_is_eval_job
        )
    return FileResponse(str(p))
