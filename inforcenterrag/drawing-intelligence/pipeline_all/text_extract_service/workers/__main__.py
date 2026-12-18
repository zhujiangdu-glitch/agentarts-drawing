"""启动 text-extract ARQ Worker。

多进程用 spawn（勿在父进程先 import paddle/paddlex 再 fork），
避免子进程继承已初始化的 PDX 状态。
"""

from __future__ import annotations

import importlib
import multiprocessing
import sys
from pathlib import Path

_PA = Path(__file__).resolve().parents[2]
if str(_PA) not in sys.path:
    sys.path.insert(0, str(_PA))
try:
    from models_cache.bootstrap import apply_models_cache

    apply_models_cache()
except Exception:
    pass

from text_extract_service.config import load_config
from text_extract_service.workers.process_entry import run_worker_process

stdlib_logging = importlib.import_module("logging")
setup_job_logging = __import__(
    "drawing_review_service.logging.job_context", fromlist=["setup_job_logging"]
).setup_job_logging


def main() -> None:
    cfg = load_config()
    setup_job_logging(
        level=cfg.log_level,
        log_file=cfg.log_file,
        console=cfg.log_console,
        retention_days=cfg.log_rotation_retention_days,
        max_bytes=cfg.log_rotation_max_bytes,
        backup_count=cfg.log_rotation_backup_count,
        datefmt=cfg.log_datefmt,
    )
    if not cfg.queue_enabled or not cfg.redis_url:
        stdlib_logging.getLogger(__name__).error(
            "队列未启用：请在 config/text-extract.yaml 设置 queue.enabled=true"
        )
        sys.exit(1)

    n = cfg.arq_worker_processes
    log = stdlib_logging.getLogger(__name__)
    log.info(
        "启动 text-extract Worker：进程=%d 每进程并发=%d redis=%s",
        n,
        cfg.arq_max_jobs,
        cfg.redis_url,
    )

    if n <= 1:
        run_worker_process()
        return

    ctx = multiprocessing.get_context("spawn")
    procs = []
    for i in range(n):
        p = ctx.Process(target=run_worker_process, name=f"text-extract-worker-{i + 1}")
        p.start()
        procs.append(p)
        log.info("已启动 worker 进程 %d/%d pid=%s", i + 1, n, p.pid)
    for p in procs:
        p.join()


if __name__ == "__main__":
    main()
