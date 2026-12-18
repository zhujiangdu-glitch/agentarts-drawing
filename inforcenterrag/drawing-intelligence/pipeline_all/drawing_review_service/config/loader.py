"""服务配置加载。"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import yaml
except ImportError as e:
    raise ImportError("请安装 PyYAML: pip install pyyaml") from e

from drawing_review_service.config.openai_endpoint import (
    OpenAICompatOptions,
    resolve_openai_endpoint,
)
from drawing_review_service.config.retry import ApiRetryConfig
from drawing_review_service.config.token_pool import (
    ApiTokenEntry,
    merge_api_tokens,
    merge_api_token_entries,
    select_api_token_by_time,
    select_api_token_entry_by_time,
)

_SERVICE_ROOT = Path(__file__).resolve().parents[1]
_PIPELINE_ALL = _SERVICE_ROOT.parent
_DEFAULT_CONFIG = _SERVICE_ROOT / "config" / "default.yaml"

_LOG_LEVELS = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
}


@dataclass
class ReviewServiceConfig:
    config_path: Path
    data_dir: Path
    rules_dir: Path
    jobs_dir: Path
    uploads_dir: Path
    standards_dir: Path
    template_config_dir: Path
    style_config_dir: Path
    dimension_service_enabled: bool
    dimension_service_base_url: str
    dimension_service_timeout_sec: int
    dimension_service_save_artifacts: bool
    llm_api_base_url: str
    llm_model_name: str
    llm_provider: str
    llm_openai_compat: OpenAICompatOptions
    llm_api_token: str
    llm_api_tokens: List[str]
    llm_api_token_entries: List[ApiTokenEntry]
    vlm_api_base_url: str
    vlm_model_name: str
    vlm_provider: str
    vlm_openai_compat: OpenAICompatOptions
    vlm_api_token: str
    vlm_api_tokens: List[str]
    vlm_api_token_entries: List[ApiTokenEntry]
    llm_timeout_sec: int
    vlm_timeout_sec: int
    llm_retry: ApiRetryConfig
    vlm_retry: ApiRetryConfig
    vision_audit_max_workers: int
    vision_merge_examples: bool
    vision_merge_group_size: int
    vision_merge_min_count: int
    vision_few_shot_max: int
    friendly_reminder_enabled: bool
    friendly_reminder_timeout_sec: int
    friendly_reminder_max_side: int
    skip_dimension_parse: bool
    skip_text_parse: bool
    text_extract_enabled: bool
    text_extract_base_url: str
    text_extract_timeout_sec: int
    audit_model_enabled: bool
    audit_model_base_url: str
    audit_model_timeout_sec: int
    audit_engine_enabled: bool
    audit_engine_base_url: str
    audit_engine_timeout_sec: int
    config_schema_enabled: bool
    config_schema_base_url: str
    config_schema_timeout_sec: int
    standard_service_enabled: bool
    standard_service_base_url: str
    standard_service_timeout_sec: int
    standards_extract_max_workers: int
    standards_map_batch_size: int
    standards_map_max_workers: int
    text_raster_dpi: int
    orientation_service_enabled: bool
    orientation_service_base_url: str
    orientation_service_timeout_sec: int
    cad_parse_service_enabled: bool
    cad_parse_service_base_url: str
    cad_parse_service_prt_base_url: str
    cad_parse_service_timeout_sec: int
    cad_parse_service_poll_interval_sec: float
    cad_parse_service_api_prefix: str
    cad_parse_service_api_style: str
    file_crypto_enabled: bool
    file_crypto_base_url: str
    file_crypto_timeout_sec: int
    file_crypto_keep_ciphertext: bool
    file_crypto_plaintext_subdir: str
    file_crypto_extensions: Optional[List[str]]
    # 日志
    log_level: int
    log_file: Path
    log_console: bool
    log_rotation_retention_days: int
    log_rotation_max_bytes: int
    log_rotation_backup_count: int
    log_datefmt: str
    # 任务队列（ARQ + Redis）
    queue_enabled: bool
    redis_url: str
    arq_worker_processes: int
    arq_max_jobs: int
    arq_job_timeout_sec: int
    recognition_enabled: bool
    recognition_jobs_dir: Path
    recognition_queue_name: str
    recognition_worker_processes: int
    recognition_max_jobs: int
    recognition_job_timeout_sec: int
    recognition_batch_max_jobs: int
    raw: Dict[str, Any]

    @property
    def pipeline_all(self) -> Path:
        return _PIPELINE_ALL

    @property
    def few_shot_merge_cache_dir(self) -> Path:
        return self.data_dir / "cache" / "few_shot_merge"

    def pick_llm_token(self, *, offset: int = 0) -> str:
        return select_api_token_by_time(self.llm_api_tokens, offset=offset)

    def pick_llm_token_entry(self, *, offset: int = 0) -> ApiTokenEntry:
        return select_api_token_entry_by_time(self.llm_api_token_entries, offset=offset)

    def pick_vlm_token(self, *, offset: int = 0) -> str:
        return select_api_token_by_time(self.vlm_api_tokens, offset=offset)

    def pick_vlm_token_entry(self, *, offset: int = 0) -> ApiTokenEntry:
        return select_api_token_entry_by_time(self.vlm_api_token_entries, offset=offset)


def _resolve_token(env_key: str, cfg_val: str, *, fallbacks: tuple[str, ...] = ()) -> str:
    for key in (env_key, *fallbacks):
        env = (os.environ.get(key) or "").strip()
        if env:
            return env if env.lower().startswith("bearer ") else f"Bearer {env}"
    raw = (cfg_val or "").strip()
    if not raw:
        return ""
    return raw if raw.lower().startswith("bearer ") else f"Bearer {raw}"


def _resolve_max_bytes(rot_cfg: dict) -> int:
    if rot_cfg.get("max_mb") is not None:
        return max(0, int(float(rot_cfg["max_mb"]) * 1024 * 1024))
    if rot_cfg.get("max_bytes") is not None:
        return max(0, int(rot_cfg["max_bytes"]))
    return 50 * 1024 * 1024


def load_config(path: Optional[str | Path] = None) -> ReviewServiceConfig:
    cfg_path = Path(path or os.environ.get("REVIEW_CONFIG") or _DEFAULT_CONFIG).expanduser().resolve()
    from drawing_review_service.config.yaml_loader import load_yaml_with_includes

    data = load_yaml_with_includes(cfg_path)

    data_dir = Path(data.get("data_dir") or (_SERVICE_ROOT / "data")).expanduser()
    if not data_dir.is_absolute():
        data_dir = (_SERVICE_ROOT / data_dir).resolve()

    llm = data.get("llm") or {}
    vlm = data.get("vlm") or {}
    audit_cfg = data.get("audit") or {}
    parse_cfg = data.get("parse") or {}
    dim_svc = parse_cfg.get("dimension_service") or {}
    text_ext = parse_cfg.get("text_extract_service") or {}
    orient_svc = parse_cfg.get("orientation_service") or {}
    cad_svc = parse_cfg.get("cad_parse_service") or {}
    file_crypto_svc = parse_cfg.get("file_crypto") or {}
    audit_svc = audit_cfg.get("audit_model_service") or {}
    engine_svc = audit_cfg.get("audit_engine_service") or {}
    tpl_cfg = data.get("template_config") or {}
    config_schema_svc = tpl_cfg.get("config_schema_service") or {}
    std_cfg = data.get("standards") or {}
    standard_svc = std_cfg.get("standard_service") or {}
    _extract_workers_raw = (
        os.environ.get("STANDARD_EXTRACT_MAX_WORKERS")
        or std_cfg.get("extract_max_workers")
        or 3
    )
    _map_batch_raw = (
        os.environ.get("STANDARD_MAP_BATCH_SIZE")
        or std_cfg.get("map_batch_size")
        or 6
    )
    _map_workers_raw = (
        os.environ.get("STANDARD_MAP_MAX_WORKERS")
        or std_cfg.get("map_max_workers")
        or 3
    )

    llm_token = _resolve_token(
        "LLM_API_TOKEN",
        str(llm.get("api_token") or ""),
        fallbacks=("VLM_API_TOKEN", "VLM_API_KEY"),
    )
    vlm_token = _resolve_token(
        "VLM_API_TOKEN",
        str(vlm.get("api_token") or ""),
        fallbacks=("LLM_API_TOKEN", "VLM_API_KEY"),
    )
    if not vlm_token:
        vlm_token = llm_token

    llm_token_entries = merge_api_token_entries(
        env_keys=("LLM_API_TOKENS", "VLM_API_TOKENS"),
        yaml_tokens=llm.get("api_tokens"),
        single_yaml=str(llm.get("api_token") or ""),
        single_env_keys=("LLM_API_TOKEN", "VLM_API_TOKEN", "VLM_API_KEY"),
    )
    vlm_token_entries = merge_api_token_entries(
        env_keys=("VLM_API_TOKENS", "LLM_API_TOKENS"),
        yaml_tokens=vlm.get("api_tokens"),
        single_yaml=str(vlm.get("api_token") or ""),
        single_env_keys=("VLM_API_TOKEN", "LLM_API_TOKEN", "VLM_API_KEY"),
    )
    llm_tokens = [e.token for e in llm_token_entries]
    vlm_tokens = [e.token for e in vlm_token_entries]
    if not llm_token_entries and llm_token:
        llm_token_entries = [ApiTokenEntry(token_id="key-1", token=llm_token)]
        llm_tokens = [llm_token]
    if not vlm_token_entries:
        vlm_token_entries = list(llm_token_entries)
        vlm_tokens = list(llm_tokens)
    if not llm_token and llm_tokens:
        llm_token = llm_tokens[0]
    if not vlm_token and vlm_tokens:
        vlm_token = vlm_tokens[0]

    from pipeline_shared.redis_config import resolve_queue_redis_url
    from pipeline_shared.service_registry import resolve_http_base_url

    dim_base_url = resolve_http_base_url(
        service="dimension",
        explicit=dim_svc.get("base_url"),
        env_key="DIMENSION_SERVICE_URL",
    )
    # 无 enabled 键时默认真（兼容旧配置）；false 时跳过标注轨
    dimension_service_enabled = bool(dim_svc.get("enabled", True))

    orient_base_url = resolve_http_base_url(
        service="orientation",
        explicit=orient_svc.get("base_url"),
        env_key="ORIENTATION_SERVICE_URL",
    )
    orientation_service_enabled = bool(orient_svc.get("enabled", True))

    cad_base_url = (
        os.environ.get("CAD_PARSE_SERVICE_URL")
        or cad_svc.get("base_url")
        or "http://10.0.62.20:18761"
    )
    cad_prt_base_url = (
        os.environ.get("CAD_PARSE_PRT_SERVICE_URL")
        or cad_svc.get("prt_base_url")
        or ""
    )
    cad_parse_service_enabled = bool(cad_svc.get("enabled", True))

    file_crypto_enabled = bool(file_crypto_svc.get("enabled", False))
    file_crypto_base_url = (
        os.environ.get("FILE_CRYPTO_SERVICE_URL")
        or file_crypto_svc.get("base_url")
        or "http://127.0.0.1:18074"
    )
    _fc_exts = file_crypto_svc.get("extensions")
    file_crypto_extensions: Optional[List[str]] = None
    if isinstance(_fc_exts, list) and _fc_exts:
        file_crypto_extensions = [
            (e if str(e).startswith(".") else f".{e}").lower() for e in _fc_exts
        ]

    queue_cfg = data.get("queue") or {}
    log_cfg = data.get("logging") or {}

    # 队列：以配置文件为准；环境变量 REDIS_URL 可临时覆盖 redis_url
    queue_enabled = bool(queue_cfg.get("enabled", False))
    redis_url = resolve_queue_redis_url(data, env_keys=("REDIS_URL",), default_db=1)
    _max_jobs_raw = queue_cfg.get("max_jobs") or 1
    _worker_proc_raw = queue_cfg.get("worker_processes") or 1
    _job_timeout_raw = queue_cfg.get("job_timeout_sec") or 3600

    # 日志：默认写入 data_dir/logs/review.log；REVIEW_LOG_FILE 可覆盖
    log_level_name = str(log_cfg.get("level") or "INFO").upper()
    log_level = _LOG_LEVELS.get(log_level_name, logging.INFO)
    log_console = bool(log_cfg.get("console", True))
    log_file_raw = (
        os.environ.get("REVIEW_LOG_FILE")
        or log_cfg.get("file")
        or "logs/review.log"
    )
    log_file = Path(str(log_file_raw)).expanduser()
    if not log_file.is_absolute():
        log_file = (data_dir / log_file).resolve()

    rot_cfg = log_cfg.get("rotation") or {}
    log_retention_days = max(0, int(rot_cfg.get("retention_days") or 0))
    log_backup_count = max(1, int(rot_cfg.get("backup_count") or 10))
    log_max_bytes = _resolve_max_bytes(rot_cfg)
    log_datefmt = str(log_cfg.get("datefmt") or "%Y-%m-%d %H:%M:%S")

    _default_retry = ApiRetryConfig()
    llm_retry = ApiRetryConfig.from_dict(llm.get("retry"), fallback=_default_retry)
    vlm_retry = ApiRetryConfig.from_dict(vlm.get("retry"), fallback=llm_retry)

    llm_ep = resolve_openai_endpoint(
        llm,
        role="llm",
        default_send_thinking=True,
    )
    vlm_ep = resolve_openai_endpoint(
        vlm,
        role="vlm",
        fallback=llm,
        default_send_thinking=llm_ep.openai_compat.send_thinking_flags,
    )

    rec = data.get("recognition") or {}
    rec_jobs = rec.get("jobs_dir") or "recognize_jobs"
    rec_jobs_path = Path(rec_jobs)
    if not rec_jobs_path.is_absolute():
        rec_jobs_path = (data_dir / rec_jobs_path).resolve()
    recognition_enabled = bool(rec.get("enabled", False))
    recognition_queue_name = str(rec.get("queue_name") or "recognition:queue").strip() or "recognition:queue"
    recognition_worker_processes = max(1, int(rec.get("worker_processes") or 2))
    recognition_max_jobs = max(1, int(rec.get("max_jobs") or 1))
    recognition_batch_max_jobs = max(1, int(rec.get("batch_max_jobs") or 50))
    _rec_job_timeout = rec.get("job_timeout_sec")
    recognition_job_timeout_sec = max(
        60,
        int(_rec_job_timeout if _rec_job_timeout is not None else _job_timeout_raw),
    )

    return ReviewServiceConfig(
        config_path=cfg_path,
        data_dir=data_dir,
        rules_dir=data_dir / "rules",
        jobs_dir=data_dir / "jobs",
        uploads_dir=data_dir / "uploads",
        standards_dir=data_dir / "standards",
        template_config_dir=data_dir / "template_config",
        style_config_dir=data_dir / "style_config",
        dimension_service_enabled=dimension_service_enabled,
        dimension_service_base_url=str(dim_base_url).rstrip("/"),
        dimension_service_timeout_sec=int(dim_svc.get("timeout_sec") or 900),
        dimension_service_save_artifacts=bool(dim_svc.get("save_artifacts", True)),
        llm_api_base_url=llm_ep.api_base_url,
        llm_model_name=llm_ep.model_name,
        llm_provider=llm_ep.provider,
        llm_openai_compat=llm_ep.openai_compat,
        llm_api_token=llm_token,
        llm_api_tokens=llm_tokens,
        llm_api_token_entries=llm_token_entries,
        vlm_api_base_url=vlm_ep.api_base_url,
        vlm_model_name=vlm_ep.model_name,
        vlm_provider=vlm_ep.provider,
        vlm_openai_compat=vlm_ep.openai_compat,
        vlm_api_token=vlm_token,
        vlm_api_tokens=vlm_tokens,
        vlm_api_token_entries=vlm_token_entries,
        llm_timeout_sec=llm_ep.timeout_sec,
        vlm_timeout_sec=vlm_ep.timeout_sec,
        llm_retry=llm_retry,
        vlm_retry=vlm_retry,
        vision_audit_max_workers=int(audit_cfg.get("vision_max_workers") or 2),
        vision_merge_examples=bool(audit_cfg.get("vision_merge_examples", True)),
        vision_merge_group_size=max(1, int(audit_cfg.get("vision_merge_group_size") or 3)),
        vision_merge_min_count=max(2, int(audit_cfg.get("vision_merge_min_count") or 2)),
        vision_few_shot_max=max(1, int(audit_cfg.get("vision_few_shot_max") or 8)),
        friendly_reminder_enabled=bool(
            (audit_cfg.get("friendly_reminder") or {}).get("enabled", False)
        ),
        friendly_reminder_timeout_sec=max(
            60,
            int(
                (audit_cfg.get("friendly_reminder") or {}).get("timeout_sec")
                or vlm_ep.timeout_sec
                or 600
            ),
        ),
        friendly_reminder_max_side=max(
            512,
            int((audit_cfg.get("friendly_reminder") or {}).get("max_side") or 1600),
        ),
        skip_dimension_parse=bool(parse_cfg.get("skip_dimension_parse", False)),
        skip_text_parse=bool(parse_cfg.get("skip_text_parse", False)),
        text_extract_enabled=bool(text_ext.get("enabled", False)),
        text_extract_base_url=resolve_http_base_url(
            service="text_extract",
            explicit=text_ext.get("base_url"),
            env_key="TEXT_EXTRACT_SERVICE_URL",
        ),
        text_extract_timeout_sec=max(60, int(text_ext.get("timeout_sec") or 900)),
        audit_model_enabled=bool(audit_svc.get("enabled", False)),
        audit_model_base_url=resolve_http_base_url(
            service="audit_model",
            explicit=audit_svc.get("base_url"),
            env_key="AUDIT_MODEL_SERVICE_URL",
        ),
        audit_model_timeout_sec=max(60, int(audit_svc.get("timeout_sec") or 900)),
        audit_engine_enabled=bool(engine_svc.get("enabled", True)),
        audit_engine_base_url=resolve_http_base_url(
            service="audit_engine",
            explicit=engine_svc.get("base_url"),
            env_key="AUDIT_ENGINE_SERVICE_URL",
        ),
        audit_engine_timeout_sec=max(30, int(engine_svc.get("timeout_sec") or 300)),
        config_schema_enabled=bool(config_schema_svc.get("enabled", False)),
        config_schema_base_url=resolve_http_base_url(
            service="config_schema",
            explicit=config_schema_svc.get("base_url"),
            env_key="CONFIG_SCHEMA_SERVICE_URL",
        ),
        config_schema_timeout_sec=max(30, int(config_schema_svc.get("timeout_sec") or 300)),
        standard_service_enabled=bool(standard_svc.get("enabled", False)),
        standard_service_base_url=resolve_http_base_url(
            service="standard",
            explicit=standard_svc.get("base_url"),
            env_key="STANDARD_SERVICE_URL",
        ),
        standard_service_timeout_sec=max(60, int(standard_svc.get("timeout_sec") or 900)),
        standards_extract_max_workers=max(1, int(_extract_workers_raw)),
        standards_map_batch_size=max(1, int(_map_batch_raw)),
        standards_map_max_workers=max(1, int(_map_workers_raw)),
        text_raster_dpi=int(parse_cfg.get("text_raster_dpi") or 150),
        orientation_service_enabled=orientation_service_enabled,
        orientation_service_base_url=str(orient_base_url).rstrip("/"),
        orientation_service_timeout_sec=max(30, int(orient_svc.get("timeout_sec") or 180)),
        cad_parse_service_enabled=cad_parse_service_enabled,
        cad_parse_service_base_url=str(cad_base_url).rstrip("/"),
        cad_parse_service_prt_base_url=str(cad_prt_base_url).rstrip("/"),
        cad_parse_service_timeout_sec=max(60, int(cad_svc.get("timeout_sec") or 900)),
        cad_parse_service_poll_interval_sec=float(cad_svc.get("poll_interval_sec") or 2.0),
        cad_parse_service_api_prefix=str(cad_svc.get("api_prefix") or "/api/v1"),
        cad_parse_service_api_style=str(cad_svc.get("api_style") or "deployed"),
        file_crypto_enabled=file_crypto_enabled,
        file_crypto_base_url=str(file_crypto_base_url).rstrip("/"),
        file_crypto_timeout_sec=max(30, int(file_crypto_svc.get("timeout_sec") or 120)),
        file_crypto_keep_ciphertext=bool(file_crypto_svc.get("keep_ciphertext", True)),
        file_crypto_plaintext_subdir=str(file_crypto_svc.get("plaintext_subdir") or "plain"),
        file_crypto_extensions=file_crypto_extensions,
        log_level=log_level,
        log_file=log_file,
        log_console=log_console,
        log_rotation_retention_days=log_retention_days,
        log_rotation_max_bytes=log_max_bytes,
        log_rotation_backup_count=log_backup_count,
        log_datefmt=log_datefmt,
        queue_enabled=queue_enabled,
        redis_url=redis_url,
        arq_worker_processes=max(1, int(_worker_proc_raw)),
        arq_max_jobs=max(1, int(_max_jobs_raw)),
        arq_job_timeout_sec=max(60, int(_job_timeout_raw)),
        recognition_enabled=recognition_enabled,
        recognition_jobs_dir=rec_jobs_path,
        recognition_queue_name=recognition_queue_name,
        recognition_worker_processes=recognition_worker_processes,
        recognition_max_jobs=recognition_max_jobs,
        recognition_job_timeout_sec=recognition_job_timeout_sec,
        recognition_batch_max_jobs=recognition_batch_max_jobs,
        raw=data,
    )
