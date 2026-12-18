"""记录正在执行的识图任务，供 AgentArts ``/ping`` 返回 HealthyBusy。"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Iterator


class InFlight:
    def __init__(self) -> None:
        self._count = 0
        self._lock = threading.Lock()

    def enter(self) -> None:
        with self._lock:
            self._count += 1

    def exit(self) -> None:
        with self._lock:
            self._count = max(0, self._count - 1)

    @property
    def busy(self) -> bool:
        with self._lock:
            return self._count > 0


inflight = InFlight()


@contextmanager
def track() -> Iterator[None]:
    inflight.enter()
    try:
        yield
    finally:
        inflight.exit()
