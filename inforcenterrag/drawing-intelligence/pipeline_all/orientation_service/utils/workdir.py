"""上传任务工作目录。"""

from __future__ import annotations

import uuid
from pathlib import Path


def make_work_dir(base_dir: Path, *, prefix: str = "jobs") -> tuple[Path, str]:
    """创建 ``{base_dir}/{prefix}/{uuid}/`` 并返回 (目录, work_id)。"""
    work_id = uuid.uuid4().hex
    work_root = (base_dir / prefix / work_id).resolve()
    work_root.mkdir(parents=True, exist_ok=True)
    return work_root, work_id


def resolve_base_dir(raw: str, *, service_root: Path) -> Path:
    p = Path(raw or "data").expanduser()
    if not p.is_absolute():
        p = (service_root / p).resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p
