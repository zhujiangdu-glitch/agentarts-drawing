"""智能识图（/api/recognize/*，独立 recognize_jobs 与 ARQ 队列）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from drawing_review_service.recognition.manager import RecognitionManager

__all__ = ["RecognitionManager"]


def __getattr__(name: str):
    if name == "RecognitionManager":
        from drawing_review_service.recognition.manager import RecognitionManager

        return RecognitionManager
    raise AttributeError(name)
