"""audit-model-service 配置。"""

from __future__ import annotations

import importlib
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from drawing_review_service.config.openai_endpoint import (
    OpenAICompatOptions,
    resolve_openai_endpoint,
)
from drawing_review_service.config.retry import ApiRetryConfig
from drawing_review_service.config.token_pool import (
    ApiTokenEntry,
    merge_api_token_entries,
    select_api_token_by_time,
    select_api_token_entry_by_time,
)

_SERVICE_ROOT = Path(__file__).resolve().parents[1]
_PIPELINE_ALL = _SERVICE_ROOT.parent
_DEFAULT_CONFIG = _SERVICE_ROOT / "config" / "default.yaml"

stdlib_logging = importlib.import_module("logging")
_LOG_LEVELS = {
    "DEBUG": stdlib_logging.DEBUG,
    "INFO": stdlib_logging.INFO,
    "WARNING": stdlib_logging.WARNING,
    "ERROR": stdlib_logging.ERROR,
}


def _resolve_max_bytes(rot_cfg: dict) -> int:
    if rot_cfg.get("max_mb") is not None:
        return max(0, int(float(rot_cfg["max_mb"]) * 1024 * 1024))
    if rot_cfg.get("max_bytes") is not None:
        return max(0, int(rot_cfg["max_bytes"]))
    return 50 * 1024 * 1024


@dataclass
class AuditModelServiceConfig:
    config_path: Path
    data_dir: Path
    pipeline_all: Path
    rules_dir: Path
    few_shot_merge_cache_dir: Path
    host: str
    port: int
    llm_api_base_url: str
    llm_model_name: str
    llm_provider: str
    llm_openai_compat: OpenAICompatOptions
    llm_api_token: str
    llm_api_tokens: List[str]
    llm_api_token_entries: List[ApiTokenEntry]
    llm_timeout_sec: int
    llm_retry: ApiRetryConfig
    vlm_api_base_url: str
    vlm_model_name: str
    vlm_provider: str
    vlm_openai_compat: OpenAICompatOptions
    vlm_api_token: str
    vlm_api_tokens: List[str]
    vlm_api_token_entries: List[ApiTokenEntry]
    vlm_timeout_sec: int
    vlm_retry: ApiRetryConfig
    vision_audit_max_workers: int
    vision_merge_examples: bool
    vision_merge_group_size: int
    vision_merge_min_count: int
    vision_few_shot_max: int
    reason_max_chars: int
    log_level: int
    log_file: Path
    log_console: bool
    log_rotation_retention_days: int
    log_rotation_max_bytes: int
    log_rotation_backup_count: int
    log_datefmt: str
    raw: Dict[str, Any]

    def pick_llm_token(self, *, offset: int = 0) -> str:
        return select_api_token_by_time(self.llm_api_tokens, offset=offset)


def load_config(path: Optional[str | Path] = None) -> AuditModelServiceConfig:
    cfg_path = Path(path or os.environ.get("AUDIT_MODEL_CONFIG") or _DEFAULT_CONFIG).expanduser().resolve()
    from drawing_review_service.config.yaml_loader import load_yaml_with_includes

    data = load_yaml_with_includes(cfg_path)

    data_dir = Path(data.get("data_dir") or (_SERVICE_ROOT / "data")).expanduser()
    if not data_dir.is_absolute():
        data_dir = (_SERVICE_ROOT / data_dir).resolve()

    pipeline_all = _PIPELINE_ALL
    llm = data.get("llm") or {}
    vlm = data.get("vlm") or {}
    srv = data.get("server") or {}
    audit_cfg = data.get("audit") or {}
    log_cfg = data.get("logging") or {}

    rules_rel = str(data.get("rules_dir") or "drawing_review_service/data/rules")
    rules_dir = (pipeline_all / rules_rel).resolve()
    cache_rel = str(data.get("few_shot_merge_cache_dir") or "drawing_review_service/data/cache/few_shot_merge")
    cache_dir = (pipeline_all / cache_rel).resolve()

    llm_token = (os.environ.get("LLM_API_TOKEN") or llm.get("api_token") or "").strip()
    if llm_token and not llm_token.lower().startswith("bearer "):
        llm_token = f"Bearer {llm_token}"
    vlm_token = (os.environ.get("VLM_API_TOKEN") or vlm.get("api_token") or "").strip()
    if vlm_token and not vlm_token.lower().startswith("bearer "):
        vlm_token = f"Bearer {vlm_token}"
    llm_token_entries = merge_api_token_entries(
        env_keys=("LLM_API_TOKENS", "VLM_API_TOKENS"),
        yaml_tokens=llm.get("api_tokens"),
        single_yaml=str(llm.get("api_token") or ""),
        single_env_keys=("LLM_API_TOKEN", "VLM_API_TOKEN", "VLM_API_KEY"),
    )
    vlm_token_entries = merge_api_token_entries(
        env_keys=("VLM_API_TOKENS", "LLM_API_TOKENS"),
        yaml_tokens=vlm.get("api_tokens") or llm.get("api_tokens"),
        single_yaml=str(vlm.get("api_token") or llm.get("api_token") or ""),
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

    rot_cfg = log_cfg.get("rotation") or {}
    log_level_name = str(log_cfg.get("level") or "INFO").upper()

    llm_ep = resolve_openai_endpoint(llm, role="llm", default_send_thinking=True)
    vlm_ep = resolve_openai_endpoint(
        vlm,
        role="vlm",
        fallback=llm,
        default_send_thinking=llm_ep.openai_compat.send_thinking_flags,
    )

    return AuditModelServiceConfig(
        config_path=cfg_path,
        data_dir=data_dir,
        pipeline_all=pipeline_all,
        rules_dir=rules_dir,
        few_shot_merge_cache_dir=cache_dir,
        host=str(srv.get("host") or "0.0.0.0"),
        port=int(srv.get("port") or 8071),
        llm_api_base_url=llm_ep.api_base_url,
        llm_model_name=llm_ep.model_name,
        llm_provider=llm_ep.provider,
        llm_openai_compat=llm_ep.openai_compat,
        llm_api_token=llm_token,
        llm_api_tokens=llm_tokens,
        llm_api_token_entries=llm_token_entries,
        llm_timeout_sec=llm_ep.timeout_sec,
        llm_retry=ApiRetryConfig.from_dict(llm.get("retry")),
        vlm_api_base_url=vlm_ep.api_base_url,
        vlm_model_name=vlm_ep.model_name,
        vlm_provider=vlm_ep.provider,
        vlm_openai_compat=vlm_ep.openai_compat,
        vlm_api_token=vlm_token,
        vlm_api_tokens=vlm_tokens,
        vlm_api_token_entries=vlm_token_entries,
        vlm_timeout_sec=vlm_ep.timeout_sec,
        vlm_retry=ApiRetryConfig.from_dict(vlm.get("retry")),
        vision_audit_max_workers=int(audit_cfg.get("vision_max_workers") or 2),
        vision_merge_examples=bool(audit_cfg.get("vision_merge_examples", True)),
        vision_merge_group_size=max(1, int(audit_cfg.get("vision_merge_group_size") or 3)),
        vision_merge_min_count=max(2, int(audit_cfg.get("vision_merge_min_count") or 2)),
        vision_few_shot_max=max(1, int(audit_cfg.get("vision_few_shot_max") or 8)),
        reason_max_chars=max(0, int(audit_cfg.get("reason_max_chars") if audit_cfg.get("reason_max_chars") is not None else 150)),
        log_level=_LOG_LEVELS.get(log_level_name, stdlib_logging.INFO),
        log_file=(data_dir / str(log_cfg.get("file") or "logs/audit_model.log")).resolve(),
        log_console=bool(log_cfg.get("console", True)),
        log_rotation_retention_days=max(0, int(rot_cfg.get("retention_days") or 0)),
        log_rotation_max_bytes=_resolve_max_bytes(rot_cfg),
        log_rotation_backup_count=max(1, int(rot_cfg.get("backup_count") or 10)),
        log_datefmt=str(log_cfg.get("datefmt") or "%Y-%m-%d %H:%M:%S"),
        raw=data,
    )
