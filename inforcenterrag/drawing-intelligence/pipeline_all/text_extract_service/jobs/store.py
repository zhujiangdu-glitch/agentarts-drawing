"""text-extract 任务状态持久化（data/tasks/{task_id}.json）。"""

from __future__ import annotations

import json
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

_locks: dict[str, threading.Lock] = {}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _lock(task_id: str) -> threading.Lock:
    if task_id not in _locks:
        _locks[task_id] = threading.Lock()
    return _locks[task_id]


@dataclass
class ExtractTask:
    task_id: str
    status: str  # pending | running | done | failed
    image_path: str = ""
    output_dir: str = ""
    job_label: str = ""
    dpi: Optional[int] = None
    error_message: str = ""
    parse_warnings: list[str] = field(default_factory=list)
    text_areas: Dict[str, Any] = field(default_factory=dict)
    artifacts: Dict[str, str] = field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""
    # full = 整页提取；table_extract = 旁路 OCR+Stage4b（结构化节点）
    job_kind: str = "full"
    text_coord_dir: str = ""
    tags_by_crop: Dict[str, List[str]] = field(default_factory=dict)
    merged: Dict[str, Any] = field(default_factory=dict)
    pages: List[Dict[str, Any]] = field(default_factory=list)
    wall_sec: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ExtractTask":
        tags_raw = data.get("tags_by_crop") or {}
        tags_by_crop: Dict[str, List[str]] = {}
        if isinstance(tags_raw, dict):
            for k, v in tags_raw.items():
                tags_by_crop[str(k)] = [str(x) for x in (v or [])] if isinstance(v, list) else []
        pages_raw = data.get("pages") or []
        pages = [p for p in pages_raw if isinstance(p, dict)] if isinstance(pages_raw, list) else []
        return cls(
            task_id=str(data["task_id"]),
            status=str(data["status"]),
            image_path=str(data.get("image_path") or ""),
            output_dir=str(data.get("output_dir") or ""),
            job_label=str(data.get("job_label") or ""),
            dpi=data.get("dpi"),
            error_message=str(data.get("error_message") or ""),
            parse_warnings=list(data.get("parse_warnings") or []),
            text_areas=dict(data.get("text_areas") or {}),
            artifacts=dict(data.get("artifacts") or {}),
            created_at=str(data.get("created_at") or ""),
            updated_at=str(data.get("updated_at") or ""),
            job_kind=str(data.get("job_kind") or "full"),
            text_coord_dir=str(data.get("text_coord_dir") or ""),
            tags_by_crop=tags_by_crop,
            merged=dict(data.get("merged") or {}) if isinstance(data.get("merged"), dict) else {},
            pages=pages,
            wall_sec=data.get("wall_sec"),
        )


class TaskStore:
    def __init__(self, tasks_dir: Path) -> None:
        self.tasks_dir = tasks_dir
        self.tasks_dir.mkdir(parents=True, exist_ok=True)

    def _path(self, task_id: str) -> Path:
        return self.tasks_dir / f"{task_id}.json"

    def create(self, task: ExtractTask) -> ExtractTask:
        now = _utc_now()
        task.created_at = now
        task.updated_at = now
        self.save(task)
        return task

    def save(self, task: ExtractTask) -> None:
        task.updated_at = _utc_now()
        path = self._path(task.task_id)
        with _lock(task.task_id):
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(task.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(path)

    def get(self, task_id: str) -> Optional[ExtractTask]:
        path = self._path(task_id)
        if not path.is_file():
            return None
        with _lock(task_id):
            data = json.loads(path.read_text(encoding="utf-8"))
        return ExtractTask.from_dict(data)
