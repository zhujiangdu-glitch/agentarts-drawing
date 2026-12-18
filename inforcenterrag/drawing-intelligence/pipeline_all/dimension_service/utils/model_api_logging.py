"""layout / symbol 模型 API 专用日志（与 dimension_service.log 分离）。"""

from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Optional, Union

from dimension_service.utils.logging_setup import _LOG_DATEFMT, _LOG_FORMAT, resolve_log_level

_MODEL_API_LOGGER_NAME = "dimension_service.model_api"

_configured = False


def get_model_api_logger() -> logging.Logger:
    return logging.getLogger(_MODEL_API_LOGGER_NAME)


def setup_model_api_logging(
    cfg: Any,
    *,
    force: bool = False,
) -> Optional[Path]:
    """从配置 ``model_api_logging`` 段初始化专用文件日志。

    Returns:
        日志文件绝对路径；未启用时返回 None。
    """
    global _configured

    raw = cfg.raw if hasattr(cfg, "raw") else (cfg if isinstance(cfg, dict) else {})
    base_dir = Path(getattr(cfg, "base_dir", None) or raw.get("base_dir") or Path(__file__).resolve().parents[1])
    api_cfg = dict(raw.get("model_api_logging") or {})
    if not bool(api_cfg.get("enabled", True)):
        return None

    if _configured and not force:
        existing = getattr(setup_model_api_logging, "_path", None)
        return existing

    log_dir = api_cfg.get("dir") or os.environ.get("DIMENSION_MODEL_API_LOG_DIR") or "logs"
    log_dir_path = Path(str(log_dir)).expanduser()
    if not log_dir_path.is_absolute():
        log_dir_path = (base_dir / log_dir_path).resolve()
    log_file = str(api_cfg.get("file") or "layout_symbol_api.log")
    path = log_dir_path / Path(log_file).name
    path.parent.mkdir(parents=True, exist_ok=True)

    lvl = resolve_log_level(api_cfg.get("level", "INFO"))
    formatter = logging.Formatter(_LOG_FORMAT, datefmt=_LOG_DATEFMT)
    api_logger = get_model_api_logger()

    if force:
        for handler in list(api_logger.handlers):
            api_logger.removeHandler(handler)
            try:
                handler.close()
            except Exception:
                pass

    if not api_logger.handlers:
        file_handler = RotatingFileHandler(
            path,
            maxBytes=int(api_cfg.get("max_bytes", 10 * 1024 * 1024)),
            backupCount=int(api_cfg.get("backup_count", 5)),
            encoding="utf-8",
        )
        file_handler.setLevel(lvl)
        file_handler.setFormatter(formatter)
        api_logger.addHandler(file_handler)
        api_logger.setLevel(lvl)
        api_logger.propagate = False

    _configured = True
    setup_model_api_logging._path = path  # type: ignore[attr-defined]
    api_logger.info("模型 API 日志已初始化: file=%s level=%s", path, logging.getLevelName(lvl))
    return path


def log_model_api_call(
    *,
    endpoint: str,
    image_basename: str,
    status: str,
    detection_count: int,
    elapsed_sec: float,
    model_id: str,
    params: Optional[dict[str, Any]] = None,
    detail: str = "",
) -> None:
    """记录单次 layout/symbol API 调用摘要。"""
    params = params or {}
    parts = [f"{k}={v}" for k, v in sorted(params.items())]
    param_str = " ".join(parts)
    msg = (
        f"endpoint={endpoint} status={status} image={image_basename} "
        f"count={detection_count} elapsed={elapsed_sec:.3f}s model={model_id}"
    )
    if param_str:
        msg = f"{msg} {param_str}"
    if detail:
        msg = f"{msg} detail={detail}"
    get_model_api_logger().info(msg)
