"""DWG / PRT 绘图区标注消费专用日志（与主服务日志分离）。"""

from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Optional, Union

from dimension_service.utils.logging_setup import _LOG_DATEFMT, _LOG_FORMAT, resolve_log_level

_DWG_LOGGER_NAME = "dimension_service.dwg_drawing.parse"
_PRT_LOGGER_NAME = "dimension_service.prt_drawing.parse"
_SECTION_FILES = {
    "dwg_drawing": "dwg_drawing_parse.log",
    "prt_drawing": "prt_drawing_parse.log",
}
_SECTION_LOGGER = {
    "dwg_drawing": _DWG_LOGGER_NAME,
    "prt_drawing": _PRT_LOGGER_NAME,
}

_configured: set[str] = set()


def get_drawing_parse_logger(section: str) -> logging.Logger:
    """按配置段返回绘图区解析 logger（``dwg_drawing`` / ``prt_drawing``）。"""
    name = _SECTION_LOGGER.get(section, f"dimension_service.{section}.parse")
    return logging.getLogger(name)


def setup_drawing_parse_logging(
    cfg: Any,
    *,
    force: bool = False,
) -> dict[str, Path]:
    """从 ``drawing_parse_logging`` 段初始化 DWG/PRT 绘图区解析日志。

    Returns:
        section → 日志文件绝对路径；未启用时返回空 dict。
    """
    raw = cfg.raw if hasattr(cfg, "raw") else (cfg if isinstance(cfg, dict) else {})
    base_dir = Path(getattr(cfg, "base_dir", None) or raw.get("base_dir") or Path(__file__).resolve().parents[1])
    parse_cfg = dict(raw.get("drawing_parse_logging") or {})
    if not bool(parse_cfg.get("enabled", True)):
        return {}

    log_dir = parse_cfg.get("dir") or os.environ.get("DIMENSION_DRAWING_PARSE_LOG_DIR") or "logs"
    log_dir_path = Path(str(log_dir)).expanduser()
    if not log_dir_path.is_absolute():
        log_dir_path = (base_dir / log_dir_path).resolve()
    log_dir_path.mkdir(parents=True, exist_ok=True)

    lvl = resolve_log_level(parse_cfg.get("level", "INFO"))
    formatter = logging.Formatter(_LOG_FORMAT, datefmt=_LOG_DATEFMT)
    out: dict[str, Path] = {}

    for section, default_file in _SECTION_FILES.items():
        if section in _configured and not force:
            existing = getattr(setup_drawing_parse_logging, "_paths", {}).get(section)
            if existing:
                out[section] = existing
            continue

        if section == "dwg_drawing":
            log_file = str(parse_cfg.get("dwg_file") or default_file)
        else:
            log_file = str(parse_cfg.get("prt_file") or default_file)

        path = log_dir_path / Path(log_file).name
        api_logger = get_drawing_parse_logger(section)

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
                maxBytes=int(parse_cfg.get("max_bytes", 10 * 1024 * 1024)),
                backupCount=int(parse_cfg.get("backup_count", 5)),
                encoding="utf-8",
            )
            file_handler.setLevel(lvl)
            file_handler.setFormatter(formatter)
            api_logger.addHandler(file_handler)
            api_logger.setLevel(lvl)
            api_logger.propagate = False
            api_logger.info("绘图区解析日志已初始化: section=%s file=%s level=%s", section, path, logging.getLevelName(lvl))

        _configured.add(section)
        out[section] = path

    setup_drawing_parse_logging._paths = out  # type: ignore[attr-defined]
    return out
