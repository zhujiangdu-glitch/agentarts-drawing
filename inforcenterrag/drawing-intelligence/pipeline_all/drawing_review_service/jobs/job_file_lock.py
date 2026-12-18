"""跨进程 job.json 读写锁与原子写入。"""

from __future__ import annotations

import contextlib
import fcntl
from pathlib import Path
from uuid import uuid4


@contextlib.contextmanager
def job_json_lock(job_dir: Path):
    """对单个任务目录的 job.json 读写加独占文件锁（跨进程）。"""
    job_dir.mkdir(parents=True, exist_ok=True)
    lock_path = job_dir / ".job.write.lock"
    with open(lock_path, "a+", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def atomic_write_text(path: Path, text: str, *, encoding: str = "utf-8") -> None:
    """写入唯一临时文件后原子替换目标路径，避免多进程共用固定 .tmp 名冲突。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{uuid4().hex}.tmp")
    try:
        tmp.write_text(text, encoding=encoding)
        tmp.replace(path)
    finally:
        if tmp.is_file():
            try:
                tmp.unlink()
            except OSError:
                pass
