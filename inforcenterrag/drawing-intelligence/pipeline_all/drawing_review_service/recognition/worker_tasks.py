"""识图 ARQ Worker 任务。"""

from __future__ import annotations

import asyncio
import logging

from drawing_review_service.config import load_config
from drawing_review_service.recognition.manager import RecognitionManager

logger = logging.getLogger(__name__)


def _sync_run(recognition_id: str, track: str) -> None:
    cfg = load_config()
    if not cfg.recognition_enabled:
        logger.warning("recognition 未启用，跳过 %s", recognition_id)
        return
    RecognitionManager(cfg).run_track(recognition_id, track)


async def run_recognition_track(ctx: dict, recognition_id: str, track: str) -> None:
    await asyncio.to_thread(_sync_run, recognition_id, track)
