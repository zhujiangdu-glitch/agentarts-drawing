"""启动 dimension ARQ Worker。

多进程用 spawn，并在子进程内再 apply models_cache，避免 fork 继承 PDX 状态。
"""

from __future__ import annotations

import logging
import multiprocessing
import os
import sys
from pathlib import Path

os.environ.setdefault("FLAGS_enable_pir_api", "0")

_PA = Path(__file__).resolve().parents[2]
if str(_PA) not in sys.path:
    sys.path.insert(0, str(_PA))
try:
    from models_cache.bootstrap import apply_models_cache

    apply_models_cache()
except Exception:
    pass

from dimension_service.config import load_config
from dimension_service.workers.process_entry import run_worker_process
from dimension_service.workers.settings import dimension_redis_url

logger = logging.getLogger(__name__)


def main() -> None:
    cfg = load_config()
    q = (cfg.raw or {}).get("queue") or {}
    redis_url = dimension_redis_url(cfg)
    if not bool(q.get("enabled")) or not redis_url:
        logger.error("队列未启用：请在 config/dimension-service.yaml 设置 queue.enabled=true")
        sys.exit(1)

    n = max(1, int(q.get("worker_processes") or 1))
    logger.info(
        "启动 dimension Worker：进程=%d 每进程并发=%d redis=%s",
        n,
        int(q.get("max_jobs") or 1),
        redis_url,
    )
    if n <= 1:
        run_worker_process()
        return
    ctx = multiprocessing.get_context("spawn")
    procs = []
    for i in range(n):
        p = ctx.Process(target=run_worker_process, name=f"dimension-worker-{i + 1}")
        p.start()
        procs.append(p)
        logger.info("已启动 worker 进程 %d/%d pid=%s", i + 1, n, p.pid)
    for p in procs:
        p.join()


if __name__ == "__main__":
    main()
