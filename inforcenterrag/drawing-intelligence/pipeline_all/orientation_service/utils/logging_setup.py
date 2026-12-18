"""orientation-service 统一日志：控制台 + 滚动文件。"""

from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional, Union

_LEVELS = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}

_LOG_FORMAT = "[%(asctime)s %(levelname)s %(filename)s:%(lineno)d] - %(message)s"
_LOG_DATEFMT = "%Y-%m-%d %H:%M:%S"
_SERVICE_LOGGER_NAME = "orientation_service"

_configured = False
_handler_snapshot: list[logging.Handler] = []
_service_level: int = logging.INFO


def resolve_log_level(level: Union[str, int]) -> int:
    if isinstance(level, int):
        return level
    return _LEVELS.get(str(level).upper(), logging.INFO)


def _service_logger() -> logging.Logger:
    return logging.getLogger(_SERVICE_LOGGER_NAME)


def setup_logging(
    *,
    level: Union[str, int] = logging.INFO,
    console_level: Optional[Union[str, int]] = None,
    log_dir: Optional[Union[str, Path]] = None,
    log_file: str = "orientation_service.log",
    max_bytes: int = 10 * 1024 * 1024,
    backup_count: int = 5,
    console: bool = True,
    force: bool = False,
) -> Path:
    """配置 ``orientation_service`` 命名空间 logger。"""
    global _configured, _service_level
    if _configured and not force:
        return _resolve_log_path(log_dir, log_file)

    lvl = resolve_log_level(level)
    console_lvl = resolve_log_level(console_level if console_level is not None else level)
    _service_level = lvl
    path = _resolve_log_path(log_dir, log_file)
    path.parent.mkdir(parents=True, exist_ok=True)

    formatter = logging.Formatter(_LOG_FORMAT, datefmt=_LOG_DATEFMT)
    svc = _service_logger()
    if force:
        for handler in list(svc.handlers):
            svc.removeHandler(handler)
            try:
                handler.close()
            except Exception:
                pass
    elif svc.handlers:
        return path

    svc.setLevel(lvl)
    svc.propagate = False

    file_handler = RotatingFileHandler(
        path,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    file_handler.setLevel(lvl)
    file_handler.setFormatter(formatter)
    svc.addHandler(file_handler)

    if console:
        stream_handler = logging.StreamHandler()
        stream_handler.setLevel(console_lvl)
        stream_handler.setFormatter(formatter)
        svc.addHandler(stream_handler)

    logging.disable(logging.NOTSET)
    _snapshot_handlers(svc)
    _configured = True
    svc.info("日志已初始化: file=%s level=%s", path, logging.getLevelName(lvl))
    return path


def _snapshot_handlers(logger: logging.Logger) -> None:
    global _handler_snapshot
    _handler_snapshot = list(logger.handlers)


def ensure_logging_handlers() -> None:
    """恢复被第三方库（如 Paddle）破坏的服务日志输出。"""
    if logging.root.manager.disable:
        logging.disable(logging.NOTSET)

    svc = _service_logger()
    if not _handler_snapshot:
        return

    svc.setLevel(_service_level)
    svc.propagate = False

    missing = [h for h in _handler_snapshot if h not in svc.handlers]
    if missing:
        for handler in missing:
            svc.addHandler(handler)
        svc.warning("检测到日志 handler 被覆盖，已恢复 %d 个 handler", len(missing))


def setup_logging_from_config(cfg, *, force: bool = False) -> Path:
    """从 ``OrientationServiceConfig`` 或含 ``logging`` 段的配置初始化日志。"""
    if hasattr(cfg, "raw"):
        raw = cfg.raw
        base_dir = cfg.base_dir.parent if hasattr(cfg, "base_dir") else Path(__file__).resolve().parents[1]
        # base_dir 为 data/ 目录；服务根为其父级 orientation_service/
        service_root = Path(__file__).resolve().parents[1]
    else:
        raw = cfg if isinstance(cfg, dict) else {}
        service_root = Path(__file__).resolve().parents[1]

    log_cfg = raw.get("logging") or {}
    log_dir = log_cfg.get("dir") or os.environ.get("ORIENTATION_SERVICE_LOG_DIR") or "logs"
    log_dir_path = Path(str(log_dir)).expanduser()
    if not log_dir_path.is_absolute():
        log_dir_path = service_root / log_dir_path

    return setup_logging(
        level=log_cfg.get("level", "INFO"),
        console_level=log_cfg.get("console_level", log_cfg.get("level", "INFO")),
        log_dir=log_dir_path,
        log_file=str(log_cfg.get("file", "orientation_service.log")),
        max_bytes=int(log_cfg.get("max_bytes", 10 * 1024 * 1024)),
        backup_count=int(log_cfg.get("backup_count", 5)),
        console=bool(log_cfg.get("console", True)),
        force=force,
    )


def _resolve_log_path(log_dir: Optional[Union[str, Path]], log_file: str) -> Path:
    if log_dir is not None:
        return Path(log_dir).expanduser().resolve() / log_file
    env_dir = os.environ.get("ORIENTATION_SERVICE_LOG_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve() / log_file
    service_root = Path(__file__).resolve().parents[1]
    return service_root / "logs" / log_file
