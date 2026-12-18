# -*- coding: utf-8 -*-
"""audit-engine-service 配置。"""

from __future__ import annotations

import importlib
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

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
class AuditEngineServiceConfig:
    config_path: Path
    data_dir: Path
    pipeline_all: Path
    rules_dir: Path
    drawing_audit_schema: Path
    text_audit_schema: Path
    host: str
    port: int
    log_level: int
    log_file: Path
    log_console: bool
    log_rotation_retention_days: int
    log_rotation_max_bytes: int
    log_rotation_backup_count: int
    log_datefmt: str
    raw: Dict[str, Any]


def load_config(path: Optional[str | Path] = None) -> AuditEngineServiceConfig:
    cfg_path = Path(
        path or os.environ.get("AUDIT_ENGINE_CONFIG") or _DEFAULT_CONFIG
    ).expanduser().resolve()
    from drawing_review_service.config.yaml_loader import load_yaml_with_includes

    data = load_yaml_with_includes(cfg_path)

    data_dir = Path(data.get("data_dir") or (_SERVICE_ROOT / "data")).expanduser()
    if not data_dir.is_absolute():
        data_dir = (_SERVICE_ROOT / data_dir).resolve()

    pipeline_all = _PIPELINE_ALL
    server = data.get("server") or {}
    paths = data.get("paths") or {}

    rules_dir = Path(
        data.get("rules_dir") or "drawing_review_service/data/rules"
    ).expanduser()
    if not rules_dir.is_absolute():
        rules_dir = (pipeline_all / rules_dir).resolve()

    drawing_schema = Path(
        paths.get("drawing_audit_schema")
        or (_SERVICE_ROOT / "config" / "drawing_audit_parameter_schema.yaml")
    )
    if not drawing_schema.is_absolute():
        drawing_schema = (_SERVICE_ROOT / drawing_schema).resolve()

    text_schema = Path(
        paths.get("text_audit_schema")
        or (_SERVICE_ROOT / "config" / "text_audit_parameter_schema.yaml")
    )
    if not text_schema.is_absolute():
        text_schema = (_SERVICE_ROOT / text_schema).resolve()

    logging_cfg = data.get("logging") or {}
    rot = logging_cfg.get("rotation") or {}
    log_file = Path(logging_cfg.get("file") or "logs/audit_engine.log")
    if not log_file.is_absolute():
        log_file = (data_dir / log_file).resolve() if str(log_file).startswith("logs") else (_SERVICE_ROOT / log_file).resolve()

    level_name = str(logging_cfg.get("level") or "INFO").upper()
    return AuditEngineServiceConfig(
        config_path=cfg_path,
        data_dir=data_dir,
        pipeline_all=pipeline_all,
        rules_dir=rules_dir,
        drawing_audit_schema=drawing_schema,
        text_audit_schema=text_schema,
        host=str(server.get("host") or "0.0.0.0"),
        port=int(server.get("port") or 8075),
        log_level=_LOG_LEVELS.get(level_name, stdlib_logging.INFO),
        log_file=log_file,
        log_console=bool(logging_cfg.get("console", True)),
        log_rotation_retention_days=int(rot.get("retention_days") or 30),
        log_rotation_max_bytes=_resolve_max_bytes(rot),
        log_rotation_backup_count=int(rot.get("backup_count") or 10),
        log_datefmt=str(logging_cfg.get("datefmt") or "%Y-%m-%d %H:%M:%S"),
        raw=data,
    )
