"""登录过程文件日志：每一步写入 logs/login.log。"""

from __future__ import annotations

import json
import logging
import threading
import traceback
import uuid
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Optional

_request_id: ContextVar[str] = ContextVar("login_request_id", default="-")

ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = ROOT / "logs"
LOG_FILE = LOG_DIR / "login.log"

_logger: Optional[logging.Logger] = None
_lock = threading.Lock()


class _RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = _request_id.get()
        return True


def log_path() -> Path:
    return LOG_FILE


def get_request_id() -> str:
    return _request_id.get()


def begin_request() -> str:
    rid = uuid.uuid4().hex[:8]
    _request_id.set(rid)
    logger = _ensure_logger()
    logger.info("=" * 72)
    logger.info("开始一次登录校验")
    return rid


def ensure_request() -> str:
    rid = _request_id.get()
    if rid and rid != "-":
        return rid
    return begin_request()


def dump(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str, indent=2)


def mask_connection_string(conn: str) -> str:
    parts = []
    for item in (conn or "").split(";"):
        item = item.strip()
        if not item:
            continue
        if "=" not in item:
            parts.append(item)
            continue
        key, value = item.split("=", 1)
        if key.strip().lower() in ("pwd", "password"):
            parts.append(f"{key}=***")
        else:
            parts.append(item)
    return ";".join(parts)


def mask_config(cfg: dict[str, Any]) -> dict[str, Any]:
    data = json.loads(json.dumps(cfg, ensure_ascii=False, default=str))
    db = data.get("database")
    if isinstance(db, dict):
        conn = db.get("connection_string") or db.get("ConnectionString")
        if isinstance(conn, str):
            masked = mask_connection_string(conn)
            if "connection_string" in db:
                db["connection_string"] = masked
            if "ConnectionString" in db:
                db["ConnectionString"] = masked
        if "password" in db:
            db["password"] = "***"
        if "pwd" in db:
            db["pwd"] = "***"
    return data


def step(title: str, **data: Any) -> None:
    logger = _ensure_logger()
    extra = {"request_id": get_request_id()}
    if data:
        logger.info("%s\n%s", title, dump(data), extra=extra)
    else:
        logger.info("%s", title, extra=extra)


def fail(title: str, ex: BaseException) -> None:
    logger = _ensure_logger()
    extra = {"request_id": get_request_id()}
    logger.error(
        "%s\n%s\n%s",
        title,
        f"{type(ex).__name__}: {ex}",
        traceback.format_exc(),
        extra=extra,
    )


def _ensure_logger() -> logging.Logger:
    global _logger
    if _logger is not None:
        return _logger
    with _lock:
        if _logger is not None:
            return _logger
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        logger = logging.getLogger("icplogin.login")
        logger.setLevel(logging.DEBUG)
        logger.propagate = False
        if not logger.handlers:
            handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
            handler.setLevel(logging.DEBUG)
            handler.addFilter(_RequestIdFilter())
            handler.setFormatter(
                logging.Formatter(
                    "%(asctime)s [%(request_id)s] %(levelname)s %(message)s",
                    datefmt="%Y-%m-%d %H:%M:%S",
                )
            )
            logger.addHandler(handler)
        _logger = logger
        return logger
