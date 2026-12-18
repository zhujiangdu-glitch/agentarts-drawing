"""ARQ Worker 任务。"""

from __future__ import annotations

import asyncio

from drawing_review_service.logging.job_context import job_logger
from text_extract_service.config import load_config
from text_extract_service.jobs.store import TaskStore
from text_extract_service.pipeline.runner import run_table_extract_with_tags
from text_extract_service.pipeline.runner import run_text_extract as execute_text_extract


def _release_gpu(task_id: str) -> None:
    try:
        from text_extract_service.pipeline import layout_ocr_vlm_pipeline as pipe

        pipe.release_gpu_cache(reason=f"task={task_id}")
    except Exception:
        pass


def _sync_run(task_id: str) -> None:
    cfg = load_config()
    store = TaskStore(cfg.data_dir / "tasks")
    task = store.get(task_id)
    log = job_logger(
        __name__,
        job_id=task_id,
        job_label=task.job_label if task else None,
        stage="parse",
        track="text",
        arq_task="text_extract",
    )
    if task is None:
        log.error("任务不存在 task_id=%s", task_id)
        return

    task.status = "running"
    store.save(task)
    log.info("Worker 开始文本四块提取 image=%s", task.image_path)

    try:
        result = execute_text_extract(
            cfg,
            task.image_path,
            task.output_dir,
            job_id=task_id,
            job_label=task.job_label,
            raster_dpi=task.dpi,
        )
        task.status = result.get("status") or "done"
        task.error_message = str(result.get("error_message") or "")
        task.parse_warnings = list(result.get("parse_warnings") or [])
        task.text_areas = dict(result.get("text_areas") or {})
        task.artifacts = dict(result.get("artifacts") or {})
        store.save(task)
        log.info("Worker 完成 status=%s", task.status)
    except Exception as e:
        log.exception("Worker 失败: %s", e)
        task.status = "failed"
        task.error_message = str(e)
        store.save(task)
    finally:
        # 保留 Layout/OCR 权重单例；清推理中间缓存，抑制显存高水位只涨不跌
        _release_gpu(task_id)


async def run_text_extract(ctx: dict, task_id: str) -> None:
    await asyncio.to_thread(_sync_run, task_id)


def _sync_run_table_extract(task_id: str) -> None:
    cfg = load_config()
    store = TaskStore(cfg.data_dir / "tasks")
    task = store.get(task_id)
    log = job_logger(
        __name__,
        job_id=task_id,
        job_label=task.job_label if task else None,
        stage="parse",
        track="text",
        arq_task="table_extract",
    )
    if task is None:
        log.error("table-extract 任务不存在 task_id=%s", task_id)
        return

    task.status = "running"
    store.save(task)
    log.info(
        "Worker 开始 table-extract dir=%s tags_n=%s",
        task.text_coord_dir,
        len(task.tags_by_crop or {}),
    )

    try:
        result = run_table_extract_with_tags(
            cfg,
            task.text_coord_dir,
            tags_by_crop=task.tags_by_crop or {},
            job_id=task_id,
            job_label=task.job_label or "table-extract",
        )
        task.status = result.get("status") or "done"
        task.error_message = str(result.get("error_message") or "")
        task.text_areas = dict(result.get("text_areas") or {})
        task.tags_by_crop = {
            str(k): [str(x) for x in (v or [])]
            for k, v in (result.get("tags_by_crop") or {}).items()
        }
        task.merged = dict(result.get("merged") or {}) if isinstance(result.get("merged"), dict) else {}
        pages = result.get("pages") or []
        task.pages = [p for p in pages if isinstance(p, dict)] if isinstance(pages, list) else []
        wall = result.get("wall_sec")
        task.wall_sec = float(wall) if wall is not None else None
        if result.get("text_coord_or_page"):
            task.artifacts = {
                **dict(task.artifacts or {}),
                "text_coord_or_page": str(result.get("text_coord_or_page")),
            }
        store.save(task)
        log.info("Worker table-extract 完成 status=%s wall=%.3fs", task.status, task.wall_sec or 0.0)
    except Exception as e:
        log.exception("Worker table-extract 失败: %s", e)
        task.status = "failed"
        task.error_message = str(e)
        store.save(task)
    finally:
        _release_gpu(task_id)


async def run_table_extract(ctx: dict, task_id: str) -> None:
    await asyncio.to_thread(_sync_run_table_extract, task_id)
