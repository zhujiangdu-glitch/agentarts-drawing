"""按 job_id / 任务名 打点的日志辅助（含轮转与时间戳）。"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path
from typing import Any, Optional, TYPE_CHECKING

# 本包名 logging 会遮蔽标准库，handlers 须通过 importlib 加载
_stdlib_logging = importlib.import_module("logging")
_handlers = importlib.import_module("logging.handlers")
RotatingFileHandler = _handlers.RotatingFileHandler
TimedRotatingFileHandler = _handlers.TimedRotatingFileHandler
StreamHandler = _stdlib_logging.StreamHandler
FileHandler = _stdlib_logging.FileHandler
LogRecord = _stdlib_logging.LogRecord
LoggerAdapter = _stdlib_logging.LoggerAdapter
Formatter = _stdlib_logging.Formatter
getLogger = _stdlib_logging.getLogger
INFO = _stdlib_logging.INFO

if TYPE_CHECKING:
    from drawing_review_service.models.schemas import ReviewJob

_STAGE_ZH = {"parse": "解析", "audit": "审核", "arq": "队列"}
_TRACK_ZH = {"text": "文本四块", "annotation": "标注"}
_ARQ_TASK_ZH = {
    "audit_only": "仅审核",
    "parse_and_audit": "解析+审核",
    "text_extract": "文本提取",
}


def job_logger(
    name: str,
    *,
    job_id: Optional[str] = None,
    job_label: Optional[str] = None,
    stage: Optional[str] = None,
    track: Optional[str] = None,
    arq_task: Optional[str] = None,
    api_key_id: Optional[str] = None,
) -> LoggerAdapter:
    extra: dict[str, Any] = {}
    if job_id:
        extra["job_id"] = job_id
    if job_label:
        extra["job_label"] = job_label
    if stage:
        extra["stage"] = stage
    if track:
        extra["track"] = track
    if arq_task:
        extra["arq_task"] = arq_task
    if api_key_id:
        extra["api_key_id"] = api_key_id
    return LoggerAdapter(getLogger(name), extra)


def job_logger_for(
    name: str,
    job: "ReviewJob",
    *,
    stage: Optional[str] = None,
    track: Optional[str] = None,
    arq_task: Optional[str] = None,
) -> LoggerAdapter:
    return job_logger(
        name,
        job_id=job.job_id,
        job_label=job.display_name,
        stage=stage,
        track=track,
        arq_task=arq_task,
    )


class JobLogFormatter(Formatter):
    """示例：2026-07-09 11:38:01 INFO name: [任务=14.pdf][id=f15e5a0a][阶段=解析] 消息"""

    def _job_context(self, record: LogRecord) -> str:
        parts: list[str] = []
        label = getattr(record, "job_label", None)
        jid = getattr(record, "job_id", None)
        if label:
            parts.append(f"任务={label}")
        if jid:
            parts.append(f"id={str(jid)[:8]}")
        stage = getattr(record, "stage", None)
        if stage:
            parts.append(f"阶段={_STAGE_ZH.get(str(stage), stage)}")
        track = getattr(record, "track", None)
        if track:
            parts.append(f"子步骤={_TRACK_ZH.get(str(track), track)}")
        api_key = getattr(record, "api_key_id", None)
        if api_key:
            parts.append(f"api_key={api_key}")
        arq = getattr(record, "arq_task", None)
        if arq:
            parts.append(f"队列任务={_ARQ_TASK_ZH.get(str(arq), arq)}")
        return f"[{']['.join(parts)}] " if parts else ""

    def format(self, record: LogRecord) -> str:
        record.job_ctx = self._job_context(record)  # type: ignore[attr-defined]
        return super().format(record)


def _resolve_max_bytes(rot_cfg: dict[str, Any]) -> int:
    """max_mb 优先；兼容旧字段 max_bytes。"""
    if rot_cfg.get("max_mb") is not None:
        return max(0, int(float(rot_cfg["max_mb"]) * 1024 * 1024))
    if rot_cfg.get("max_bytes") is not None:
        return max(0, int(rot_cfg["max_bytes"]))
    return 50 * 1024 * 1024


def _build_file_handler(
    path: Path,
    formatter: Formatter,
    *,
    retention_days: int = 0,
    max_bytes: int = 50 * 1024 * 1024,
    backup_count: int = 10,
) -> StreamHandler:
    if retention_days > 0:
        handler: StreamHandler = TimedRotatingFileHandler(
            path,
            when="midnight",
            interval=1,
            backupCount=retention_days,
            encoding="utf-8",
        )
        handler.suffix = "%Y-%m-%d"
    elif max_bytes > 0:
        handler = RotatingFileHandler(
            path,
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding="utf-8",
        )
    else:
        handler = FileHandler(path, encoding="utf-8")
    handler.setFormatter(formatter)
    return handler


def setup_job_logging(
    *,
    level: int = INFO,
    log_file: Optional[Path] = None,
    console: bool = True,
    retention_days: int = 30,
    max_bytes: int = 50 * 1024 * 1024,
    backup_count: int = 10,
    datefmt: str = "%Y-%m-%d %H:%M:%S",
) -> None:
    msg_fmt = "%(asctime)s %(levelname)s %(name)s: %(job_ctx)s%(message)s"
    formatter = JobLogFormatter(msg_fmt, datefmt=datefmt)
    root = getLogger()
    root.handlers.clear()
    root.setLevel(level)

    if console:
        sh = StreamHandler(sys.stdout)
        sh.setFormatter(formatter)
        root.addHandler(sh)

    if log_file is not None:
        path = Path(log_file).expanduser().resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        fh = _build_file_handler(
            path,
            formatter,
            retention_days=retention_days,
            max_bytes=max_bytes,
            backup_count=backup_count,
        )
        root.addHandler(fh)


def setup_job_logging_from_config(cfg: Any) -> None:
    setup_job_logging(
        level=int(getattr(cfg, "log_level", INFO)),
        log_file=getattr(cfg, "log_file", None),
        console=bool(getattr(cfg, "log_console", True)),
        retention_days=int(getattr(cfg, "log_rotation_retention_days", 30)),
        max_bytes=int(getattr(cfg, "log_rotation_max_bytes", 50 * 1024 * 1024)),
        backup_count=int(getattr(cfg, "log_rotation_backup_count", 10)),
        datefmt=str(getattr(cfg, "log_datefmt", "%Y-%m-%d %H:%M:%S")),
    )
