"""跨服务统一日志（与 drawing_review_service/logging/job_context.py 同步）。"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Optional

_STAGE_ZH = {"parse": "解析", "audit": "审核", "arq": "队列"}
_TRACK_ZH = {"text": "文本四块", "annotation": "标注"}


def job_logger(
    name: str,
    *,
    job_id: Optional[str] = None,
    job_label: Optional[str] = None,
    stage: Optional[str] = None,
    track: Optional[str] = None,
    arq_task: Optional[str] = None,
) -> logging.LoggerAdapter:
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
    return logging.LoggerAdapter(logging.getLogger(name), extra)


class JobLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        parts: list[str] = []
        if getattr(record, "job_label", None):
            parts.append(f"任务={record.job_label}")
        if getattr(record, "job_id", None):
            parts.append(f"id={str(record.job_id)[:8]}")
        stage = getattr(record, "stage", None)
        if stage:
            parts.append(f"阶段={_STAGE_ZH.get(str(stage), stage)}")
        track = getattr(record, "track", None)
        if track:
            parts.append(f"子步骤={_TRACK_ZH.get(str(track), track)}")
        arq = getattr(record, "arq_task", None)
        if arq:
            parts.append(f"队列任务={arq}")
        prefix = f"[{']['.join(parts)}] " if parts else ""
        return prefix + super().format(record)


def setup_job_logging(level: int = logging.INFO) -> None:
    fmt = "%(levelname)s %(name)s: %(message)s"
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(level=level, format=fmt)
    formatter = JobLogFormatter(fmt)
    for handler in root.handlers:
        handler.setFormatter(formatter)
    root.setLevel(level)
    log_path = (os.environ.get("REVIEW_LOG_FILE") or "").strip()
    if log_path:
        path = Path(log_path).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(path, encoding="utf-8")
        fh.setFormatter(formatter)
        root.addHandler(fh)
