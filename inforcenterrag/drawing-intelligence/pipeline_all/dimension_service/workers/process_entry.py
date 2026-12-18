"""可被 multiprocessing.spawn pickle 的 dimension worker 入口。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("FLAGS_enable_pir_api", "0")

from arq import run_worker

from dimension_service.workers.settings import WorkerSettings


def run_worker_process() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    try:
        from models_cache.bootstrap import apply_models_cache

        apply_models_cache()
    except Exception:
        pass
    run_worker(WorkerSettings)
