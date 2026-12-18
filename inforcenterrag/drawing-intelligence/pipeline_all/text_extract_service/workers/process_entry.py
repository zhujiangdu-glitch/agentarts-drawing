"""可被 multiprocessing.spawn pickle 的 worker 进程入口。

勿把 Process(target=...) 绑到 ``__main__`` 里的函数（``python -m`` 下会失败）。
"""

from __future__ import annotations

import sys
from pathlib import Path

from arq import run_worker

from text_extract_service.workers.settings import WorkerSettings


def run_worker_process() -> None:
    """单个 ARQ worker 进程：先落 models_cache，再跑 worker。"""
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from models_cache.bootstrap import apply_models_cache

    apply_models_cache()
    run_worker(WorkerSettings)
