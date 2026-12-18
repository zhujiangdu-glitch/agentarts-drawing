"""启动 ARQ Worker（进程数见 config/default.yaml → queue.worker_processes）。"""

from __future__ import annotations

import logging
import multiprocessing
import sys

from arq import run_worker

from drawing_review_service.config import load_config
from drawing_review_service.logging.job_context import setup_job_logging_from_config
from drawing_review_service.workers.settings import WorkerSettings

logger = logging.getLogger(__name__)


def _run_one_worker() -> None:
    run_worker(WorkerSettings)


def main() -> None:
    cfg = load_config()
    setup_job_logging_from_config(cfg)

    if not cfg.queue_enabled or not cfg.redis_url:
        logger.error(
            "队列未启用：请在 config/default.yaml 设置 queue.enabled=true 且 queue.redis_url"
        )
        sys.exit(1)

    n = cfg.arq_worker_processes
    logger.info(
        "启动 ARQ Worker：进程数=%d 每进程并发=%d redis=%s",
        n,
        cfg.arq_max_jobs,
        cfg.redis_url,
    )

    if n <= 1:
        _run_one_worker()
        return

    procs: list[multiprocessing.Process] = []
    for i in range(n):
        p = multiprocessing.Process(target=_run_one_worker, name=f"review-worker-{i + 1}")
        p.start()
        procs.append(p)
        logger.info("已启动 worker 进程 %d/%d pid=%s", i + 1, n, p.pid)

    for p in procs:
        p.join()


if __name__ == "__main__":
    main()
