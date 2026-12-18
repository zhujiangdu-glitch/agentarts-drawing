"""[ASYNC-PIPELINE] dimension 任务状态持久化（data/tasks/{task_id}.json）。"""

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
class DimensionTask:
    task_id: str
    status: str  # pending | running | done | failed
    image_path: str
    output_dir: str
    job_label: str = ""
    save_artifacts: bool = True
    pages: Optional[List[int]] = None
    error_message: str = ""
    result: Dict[str, Any] = field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "DimensionTask":
        pages = data.get("pages")
        return cls(
            task_id=str(data["task_id"]),
            status=str(data["status"]),
            image_path=str(data["image_path"]),
            output_dir=str(data["output_dir"]),
            job_label=str(data.get("job_label") or ""),
            save_artifacts=bool(data.get("save_artifacts", True)),
            pages=[int(x) for x in pages] if isinstance(pages, list) else None,
            error_message=str(data.get("error_message") or ""),
            result=dict(data.get("result") or {}),
            created_at=str(data.get("created_at") or ""),
            updated_at=str(data.get("updated_at") or ""),
        )


class TaskStore:
    def __init__(self, tasks_dir: Path) -> None:
        self.tasks_dir = Path(tasks_dir)
        self.tasks_dir.mkdir(parents=True, exist_ok=True)

    def _path(self, task_id: str) -> Path:
        return self.tasks_dir / f"{task_id}.json"

    def create(self, task: DimensionTask) -> DimensionTask:
        now = _utc_now()
        task.created_at = now
        task.updated_at = now
        self.save(task)
        return task

    def save(self, task: DimensionTask) -> None:
        task.updated_at = _utc_now()
        path = self._path(task.task_id)
        with _lock(task.task_id):
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(task.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(path)

    def get(self, task_id: str) -> Optional[DimensionTask]:
        path = self._path(task_id)
        if not path.is_file():
            return None
        with _lock(task_id):
            data = json.loads(path.read_text(encoding="utf-8"))
        return DimensionTask.from_dict(data)
