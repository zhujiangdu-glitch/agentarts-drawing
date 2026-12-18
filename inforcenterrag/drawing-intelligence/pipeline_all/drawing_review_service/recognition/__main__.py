"""识图 ARQ Worker 入口：python -m drawing_review_service.recognition"""

from __future__ import annotations

import logging
import multiprocessing
import sys

from arq import run_worker

from drawing_review_service.config import load_config
from drawing_review_service.logging.job_context import setup_job_logging_from_config
from drawing_review_service.recognition.worker_settings import RecognitionWorkerSettings

logger = logging.getLogger(__name__)


def _run_one_worker() -> None:
    run_worker(RecognitionWorkerSettings)


def main() -> None:
    cfg = load_config()
    setup_job_logging_from_config(cfg)
    if not cfg.recognition_enabled:
        logger.error("recognition.enabled=false，无需启动识图 Worker")
        sys.exit(1)
    if not cfg.queue_enabled or not cfg.redis_url:
        logger.error("队列未启用：请配置 queue.enabled 与 redis_url")
        sys.exit(1)

    n = cfg.recognition_worker_processes
    logger.info(
        "启动识图 ARQ Worker：进程数=%d 每进程并发=%d queue=%s redis=%s",
        n,
        cfg.recognition_max_jobs,
        cfg.recognition_queue_name,
        cfg.redis_url,
    )

    if n <= 1:
        _run_one_worker()
        return

    procs: list[multiprocessing.Process] = []
    for i in range(n):
        p = multiprocessing.Process(target=_run_one_worker, name=f"recognition-worker-{i + 1}")
        p.start()
        procs.append(p)
        logger.info("已启动识图 worker 进程 %d/%d pid=%s", i + 1, n, p.pid)

    for p in procs:
        p.join()


if __name__ == "__main__":
    main()
