"""ARQ Worker：从 Redis 取任务，读写 data/jobs/{id}/job.json。

分轨任务各占独立 Worker：文本轨审完即可释放槽位，不必与标注轨同 job 串行。
"""

from __future__ import annotations

import asyncio
import logging

from drawing_review_service.config import load_config
from drawing_review_service.jobs.manager import JobManager
from drawing_review_service.logging.job_context import job_logger
from drawing_review_service.models.schemas import JobStatus

logger = logging.getLogger(__name__)


def _sync_parse_and_audit_track(job_id: str, track: str, rule_ids: list[str]) -> None:
    cfg = load_config()
    mgr = JobManager(cfg)
    job = mgr.get_job(job_id)
    log = job_logger(
        __name__,
        job_id=job_id,
        job_label=job.display_name if job else None,
        stage="arq",
        arq_task="parse_and_audit_track",
        track=track,
    )
    if job is None:
        log.error("找不到任务目录 data/jobs/%s/", job_id)
        return
    log.info("Worker 开始：分轨流水线（解析→本轨审核）")
    mgr.run_track_pipeline(job_id, track, rule_ids, audit_only=False)


def _sync_audit_track(job_id: str, track: str, rule_ids: list[str]) -> None:
    cfg = load_config()
    mgr = JobManager(cfg)
    job = mgr.get_job(job_id)
    log = job_logger(
        __name__,
        job_id=job_id,
        job_label=job.display_name if job else None,
        stage="arq",
        arq_task="audit_track",
        track=track,
    )
    if job is None:
        log.error("找不到任务目录 data/jobs/%s/", job_id)
        return
    log.info("Worker 开始：分轨仅审核")
    mgr.run_track_pipeline(job_id, track, rule_ids, audit_only=True)


def _sync_parse_and_audit(job_id: str, rule_ids: list[str]) -> None:
    """兼容旧队列消息：立即按轨重新入队并返回，避免长时间占槽。"""
    cfg = load_config()
    mgr = JobManager(cfg)
    job = mgr.get_job(job_id)
    log = job_logger(
        __name__,
        job_id=job_id,
        job_label=job.display_name if job else None,
        stage="arq",
        arq_task="parse_and_audit",
    )
    if job is None:
        log.error("找不到任务目录 data/jobs/%s/", job_id)
        return
    if job.status == JobStatus.FAILED:
        log.error("任务已失败，跳过")
        return
    log.info("兼容入口：改为分轨入队")
    mgr.schedule_track_pipelines(job, rule_ids)


def _sync_audit_only(job_id: str, rule_ids: list[str]) -> None:
    """兼容旧队列消息：拆成各轨审核入队。"""
    cfg = load_config()
    mgr = JobManager(cfg)
    job = mgr.get_job(job_id)
    log = job_logger(
        __name__,
        job_id=job_id,
        job_label=job.display_name if job else None,
        stage="arq",
        arq_task="audit_only",
    )
    if job is None:
        log.error("找不到任务目录 data/jobs/%s/", job_id)
        return
    log.info("兼容入口：改为分轨仅审核入队")
    mgr.schedule_audit_tracks(job, rule_ids)


async def run_parse_and_audit_track(
    ctx: dict, job_id: str, track: str, rule_ids: list[str]
) -> None:
    await asyncio.to_thread(_sync_parse_and_audit_track, job_id, track, rule_ids)


async def run_audit_track(ctx: dict, job_id: str, track: str, rule_ids: list[str]) -> None:
    await asyncio.to_thread(_sync_audit_track, job_id, track, rule_ids)


async def run_parse_and_audit(ctx: dict, job_id: str, rule_ids: list[str]) -> None:
    await asyncio.to_thread(_sync_parse_and_audit, job_id, rule_ids)


async def run_audit_only(ctx: dict, job_id: str, rule_ids: list[str]) -> None:
    await asyncio.to_thread(_sync_audit_only, job_id, rule_ids)
