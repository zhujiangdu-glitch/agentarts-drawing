"""[ASYNC-PIPELINE] ARQ Worker：执行 dimension 标注提取。"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any, Dict, List

from dimension_service.config import load_config
from dimension_service.jobs.store import TaskStore
from dimension_service.pipeline import DimensionExtractionPipeline
from dimension_service.utils.logging_setup import ensure_logging_handlers, setup_logging_from_config

logger = logging.getLogger(__name__)


def _export_rows_to_api_dicts(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """与 api.app._rows_to_response 字段对齐，便于 gateway 复用 extract 响应形状。"""
    out: List[Dict[str, Any]] = []
    for r in rows:
        out.append(
            {
                "index": int(r.get("index") or 0),
                "region": str(r.get("region", "")),
                "source": str(r.get("source", "")),
                "content": str(r.get("content", "")),
                "vlm_json": str(r.get("vlm_json", "")),
                "summary": str(r.get("summary", "")),
                "confidence": float(r.get("confidence", 0) or 0),
                "artifact_tag": str(r.get("artifact_tag", "")),
                "detection_box": str(r.get("detection_box", "")),
                "dimension_attribute_ids": list(r.get("dimension_attribute_ids") or []),
                "dimension_attributes_zh": str(r.get("dimension_attributes_zh") or ""),
                "dimension_attributes_en": str(r.get("dimension_attributes_en") or ""),
                "dimension_type": str(r.get("dimension_type") or ""),
            }
        )
    return out


def _sync_run(task_id: str) -> None:
    cfg = load_config()
    setup_logging_from_config(cfg)
    ensure_logging_handlers()
    store = TaskStore(Path(cfg.base_dir) / "data" / "tasks")
    task = store.get(task_id)
    if task is None:
        logger.error("任务不存在 task_id=%s", task_id)
        return

    task.status = "running"
    store.save(task)
    display_name = (task.job_label or "").strip() or Path(task.image_path).name
    logger.info(
        "识别开始 filename=%s task=%s source=%s output=%s",
        display_name,
        task_id,
        task.image_path,
        task.output_dir,
    )
    try:
        pipeline = DimensionExtractionPipeline(cfg)
        result = pipeline.run(
            task.image_path,
            task.output_dir,
            save_artifacts=task.save_artifacts,
        )
        task.result = {
            "source_path": task.image_path,
            "source_type": "image",
            "page_count": 1,
            "elapsed_sec": float(result.elapsed_sec or 0),
            "pages": [
                {
                    "page_index": 1,
                    "image_path": result.image_path,
                    "output_dir": result.output_dir,
                    "elapsed_sec": float(result.elapsed_sec or 0),
                    "rows": _export_rows_to_api_dicts(list(result.export_rows or [])),
                    "artifact_paths": dict(result.artifact_paths or {}),
                }
            ],
        }
        task.status = "done"
        task.error_message = ""
        store.save(task)
        n_rows = len(task.result["pages"][0]["rows"])
        logger.info("Worker 完成 task=%s rows=%d", task_id, n_rows)
    except Exception as e:
        logger.exception("Worker 失败 task=%s: %s", task_id, e)
        task.status = "failed"
        task.error_message = str(e)
        store.save(task)


async def run_dimension_extract(ctx: dict, task_id: str) -> None:
    await asyncio.to_thread(_sync_run, task_id)
