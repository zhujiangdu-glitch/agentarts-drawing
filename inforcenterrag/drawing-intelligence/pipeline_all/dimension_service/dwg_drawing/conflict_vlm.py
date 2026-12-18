"""symbol 裁切 + VLM：冲突消歧与强制 VLM 类别。"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from PIL import Image

from dimension_service.config import PipelineConfig
from dimension_service.dwg_drawing.ingest import CadAnnotation
from dimension_service.dwg_drawing.merge import SymbolVlmTask, UnifiedAnnotation
from dimension_service.modules.vlm.client import VlmClient, VlmResult, write_vlm_results_json
from dimension_service.schemas import VlmJob

logger = logging.getLogger(__name__)


def _vlm_out_is_valid(vlm_out: Optional[str]) -> bool:
    return bool(vlm_out and vlm_out not in ("无", ""))


def _pick_best_cad_match(matches: List[tuple[CadAnnotation, float]]) -> CadAnnotation:
    return max(
        matches,
        key=lambda item: (float(item[1]), len((item[0].raw_text or "").strip())),
    )[0]


def _symbol_fallback_annotation(
    task: SymbolVlmTask,
    *,
    resolved: str = "symbol_only_vlm_failed",
) -> UnifiedAnnotation:
    return UnifiedAnnotation(
        bbox=list(task.symbol_xyxy),
        content=task.symbol_label,
        origin="symbol",
        symbol_label=task.symbol_label,
        confidence=float(task.symbol_confidence),
        matched=False,
        extras={
            "conflict_resolved": resolved,
            "vlm_task_kind": task.task_kind,
        },
    )


def _task_fallback_annotation(
    task: SymbolVlmTask,
    *,
    resolved: str = "cad_fallback",
) -> UnifiedAnnotation:
    if task.cad_matches:
        cad = _pick_best_cad_match(task.cad_matches)
        return _cad_fallback_annotation(cad, resolved=resolved)
    return _symbol_fallback_annotation(task, resolved=resolved)


def _cad_fallback_annotation(cad: CadAnnotation, *, resolved: str = "cad_fallback") -> UnifiedAnnotation:
    return UnifiedAnnotation(
        bbox=list(cad.bbox_px),
        content=(cad.raw_text or "").strip(),
        origin="cad",
        cad_type=cad.cad_type,
        categories=list(cad.categories),
        confidence=0.0,
        matched=False,
        extras={**dict(cad.extras), "conflict_resolved": resolved},
    )


def _vlm_success_annotation(
    task: SymbolVlmTask,
    vlm_out: str,
    *,
    vlm_summary: Optional[str] = None,
) -> UnifiedAnnotation:
    try:
        obj = json.loads(vlm_out)
    except json.JSONDecodeError:
        obj = {}
    raw_text = str((obj or {}).get("raw_text") or "").strip()
    if task.task_kind == "conflict":
        resolved = "vlm"
    elif task.task_kind == "symbol_only":
        resolved = "symbol_only_vlm"
    elif task.task_kind == "matched_vlm":
        resolved = "matched_vlm"
    else:
        resolved = "force_vlm"
    out_bbox = list(task.crop_xyxy or task.symbol_xyxy)
    return UnifiedAnnotation(
        bbox=out_bbox,
        content=raw_text or task.symbol_label,
        origin="merged",
        cad_type="",
        categories=[],
        symbol_label=task.symbol_label,
        confidence=float(task.symbol_confidence),
        matched=True,
        extras={
            "vlm_json": vlm_out,
            "vlm_summary": vlm_summary or "",
            "conflict_resolved": resolved,
            "vlm_task_kind": task.task_kind,
            "conflict_cad_count": len(task.cad_matches),
        },
    )


def _task_crop_xyxy(task: SymbolVlmTask) -> List[float]:
    return list(map(float, task.crop_xyxy or task.symbol_xyxy))


def _build_vlm_job(
    task: SymbolVlmTask,
    *,
    crop_path: str,
    crop_name: str,
) -> VlmJob:
    xyxy = _task_crop_xyxy(task)
    return VlmJob(
        index=task.symbol_index,
        crop_path=crop_path,
        crop_name=crop_name,
        det={
            "class_name": task.symbol_label,
            "confidence": float(task.symbol_confidence),
            "xyxy": xyxy,
        },
        xyxy=xyxy,
    )


def _save_symbol_crop(image_path: Path, task: SymbolVlmTask, crop_dir: Path) -> Optional[VlmJob]:
    if not image_path.is_file():
        return None
    with Image.open(image_path) as img:
        iw, ih = img.size
        x1, y1, x2, y2 = _task_crop_xyxy(task)
        x1_i = max(0, int(round(x1)))
        y1_i = max(0, int(round(y1)))
        x2_i = min(iw, int(round(x2)))
        y2_i = min(ih, int(round(y2)))
        if x2_i <= x1_i or y2_i <= y1_i:
            return None
        crop_dir.mkdir(parents=True, exist_ok=True)
        cls_safe = str(task.symbol_label or "unk").replace("/", "_")
        prefix_by_kind = {
            "force_yolo_class": "force",
            "symbol_only": "symbol_only",
            "matched_vlm": "matched",
        }
        prefix = prefix_by_kind.get(task.task_kind, "conflict")
        crop_name = f"{prefix}_{task.symbol_index:03d}_{cls_safe}.png"
        crop_path = crop_dir / crop_name
        img.crop((x1_i, y1_i, x2_i, y2_i)).save(crop_path, format="PNG")
    return _build_vlm_job(
        task,
        crop_path=str(crop_path),
        crop_name=crop_name,
    )


def _try_create_vlm_client(cfg: PipelineConfig) -> Optional[VlmClient]:
    if not list(getattr(cfg, "vlm_api_tokens", None) or []):
        return None
    try:
        return VlmClient(cfg)
    except ValueError:
        return None


def resolve_symbol_vlm_tasks(
    tasks: List[SymbolVlmTask],
    image_path: str | Path,
    crop_dir: str | Path,
    cfg: PipelineConfig,
    *,
    conflict_vlm_enabled: bool = True,
    discard_symbol_fallback: bool = False,
    results_json_path: Optional[str | Path] = None,
) -> tuple[List[UnifiedAnnotation], Dict[str, Any]]:
    """对 VLM 任务跑 symbol 裁切识别；有效则 symbol bbox + VLM JSON，否则回退 CAD 或丢弃 symbol。

    ``force_yolo_class`` / ``symbol_only`` 始终尝试 VLM；``conflict`` 受 ``conflict_vlm_enabled`` 控制。
    ``discard_symbol_fallback=true`` 时，无 CAD 匹配且 VLM 无效则丢弃 YOLO 框（不回退 label）。
    """
    stats: Dict[str, Any] = {
        "vlm_tasks": len(tasks),
        "conflict_tasks": sum(1 for t in tasks if t.task_kind == "conflict"),
        "force_vlm_tasks": sum(1 for t in tasks if t.task_kind == "force_yolo_class"),
        "symbol_only_tasks": sum(1 for t in tasks if t.task_kind == "symbol_only"),
        "matched_vlm_tasks": sum(1 for t in tasks if t.task_kind == "matched_vlm"),
        "vlm_attempted": 0,
        "vlm_resolved": 0,
        "cad_fallback": 0,
        "symbol_fallback": 0,
        "symbol_discarded": 0,
        "vlm_skipped": 0,
        "elapsed_sec": 0.0,
    }
    if not tasks:
        return [], stats

    image_path = Path(image_path).expanduser().resolve()
    crop_dir = Path(crop_dir).expanduser().resolve()
    resolved: List[UnifiedAnnotation] = []
    vlm_results: List[VlmResult] = []
    t0 = time.perf_counter()

    def _task_needs_vlm(task: SymbolVlmTask) -> bool:
        if task.task_kind in {"force_yolo_class", "symbol_only", "matched_vlm"}:
            return True
        return conflict_vlm_enabled

    def _record_fallback(task: SymbolVlmTask, *, reason: str) -> None:
        if discard_symbol_fallback and not task.cad_matches:
            stats["symbol_discarded"] += 1
            return
        resolved.append(_task_fallback_annotation(task, resolved=reason))
        if task.cad_matches:
            stats["cad_fallback"] += 1
        else:
            stats["symbol_fallback"] += 1

    needs_vlm = any(_task_needs_vlm(t) for t in tasks)
    client = _try_create_vlm_client(cfg) if needs_vlm else None
    if needs_vlm and client is None:
        logger.warning("VLM 任务需要调用但未配置 API Token，将回退为 CAD 或丢弃 symbol")
        stats["vlm_skipped"] = sum(1 for t in tasks if _task_needs_vlm(t))

    jobs: List[VlmJob] = []
    job_tasks: List[SymbolVlmTask] = []
    for task in tasks:
        if not _task_needs_vlm(task):
            _record_fallback(task, reason="conflict_vlm_disabled")
            continue
        if client is None:
            _record_fallback(task, reason="cad_fallback")
            continue
        job = _save_symbol_crop(image_path, task, crop_dir)
        if job is None:
            _record_fallback(task, reason="cad_fallback")
            continue
        jobs.append(job)
        job_tasks.append(task)

    if client is not None and jobs:
        stats["vlm_attempted"] = len(jobs)
        vlm_results = client.recognize_batch(jobs, verbose=False)
        for task, result in zip(job_tasks, vlm_results):
            if _vlm_out_is_valid(result.vlm_out):
                assert result.vlm_out is not None
                resolved.append(
                    _vlm_success_annotation(
                        task,
                        result.vlm_out,
                        vlm_summary=result.vlm_summary,
                    )
                )
                stats["vlm_resolved"] += 1
            else:
                _record_fallback(task, reason="cad_fallback")

    stats["elapsed_sec"] = round(time.perf_counter() - t0, 3)
    if results_json_path and vlm_results:
        write_vlm_results_json(
            vlm_results,
            str(results_json_path),
            wall_sec=float(stats["elapsed_sec"]),
            workers=int(getattr(cfg, "vlm_max_workers", 1) or 1),
        )
    return resolved, stats


# 兼容旧函数名
resolve_symbol_cad_conflicts = resolve_symbol_vlm_tasks
