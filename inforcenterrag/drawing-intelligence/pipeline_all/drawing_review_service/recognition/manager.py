"""识图任务编排（独立目录，不入审图 list_jobs）。"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from uuid import uuid4

from drawing_review_service.config.loader import ReviewServiceConfig
from drawing_review_service.jobs.manager import JobManager
from drawing_review_service.parse.input_resolver import inspect_media, resolve_pages
from drawing_review_service.parse.prt_grouping import resolve_group_paths
from drawing_review_service.recognition import persist
from drawing_review_service.recognition.schemas import (
    VALID_TRACKS,
    RecognitionBatch,
    RecognitionBatchStatus,
    RecognitionJob,
    RecognitionStatus,
    TrackStatus,
    aggregate_batch_status,
)
from drawing_review_service.models.schemas import TEXT_AREA_LABELS, TEXT_AREA_TARGETS
from drawing_review_service.recognition.track_runner import run_annotation_track, run_text_track
from pipeline_shared.license_guard import ensure_license

logger = logging.getLogger(__name__)

_CAD_MEDIA = frozenset({"dwg", "prt"})


def _viewer_image_path(job: RecognitionJob, merged: Dict[str, Any]) -> str:
    """展示底图：CAD 任务不用源 DWG/PRT，优先解析产物 PDF/预览图。"""
    arts = merged.get("parse_artifacts") or {}
    candidates = [
        merged.get("image_path"),
        arts.get("parse_image_path"),
        arts.get("preview_png"),
        arts.get("image_path"),
        arts.get("cad_pdf_path"),
    ]
    for raw in candidates:
        if not raw:
            continue
        p = Path(str(raw)).expanduser()
        if not p.is_file():
            continue
        if job.media_type in _CAD_MEDIA and p.suffix.lower() in (".dwg", ".prt"):
            continue
        return str(p.resolve())
    return str(job.source_path if job.media_type in _CAD_MEDIA else (merged.get("image_path") or job.image_path))


def _normalize_tracks(raw: Optional[List[str]]) -> List[str]:
    if not raw:
        return ["text", "annotation"]
    out = []
    for t in raw:
        s = str(t).strip().lower()
        if s in VALID_TRACKS and s not in out:
            out.append(s)
    return out or ["text", "annotation"]


class RecognitionManager:
    def __init__(self, cfg: ReviewServiceConfig) -> None:
        self.cfg = cfg
        self.jobs_root = cfg.recognition_jobs_dir
        self.jobs_root.mkdir(parents=True, exist_ok=True)
        self._staging = JobManager(cfg)

    def _meta_for_run(self, job: RecognitionJob) -> Dict[str, Any]:
        work = persist.job_dir(self.jobs_root, job.recognition_id)
        return {
            "recognition_id": job.recognition_id,
            "work_dir": str(work),
            "source_path": job.source_path,
            "source_filename": job.source_filename,
            "media_type": job.media_type,
            "raster_path": job.image_path,
            "image_path": job.image_path,
            "page_1based": job.page_1based,
            "total_pages": job.total_pages,
            "pages_spec": job.pages_spec,
            "prt_model_path": job.prt_model_path,
            "prt_model_paths": job.prt_model_paths,
        }

    def _resolve_page_for_job(
        self,
        source_path: str,
        work: Path,
        *,
        pages_spec: str,
    ):
        pages = resolve_pages(source_path, work / "resolve", pages_spec=pages_spec or "1")
        if not pages:
            raise ValueError("无法解析输入页")
        if len(pages) == 1:
            return pages[0]
        # 多页规格时取规格中第一页（与单任务单页识图一致）
        from drawing_review_service.parse.input_resolver import parse_pages_spec, pdf_page_count, is_pdf_path

        src = str(source_path)
        if is_pdf_path(src):
            idxs = parse_pages_spec(pages_spec, pdf_page_count(src))
            want = idxs[0] if idxs else 0
            for p in pages:
                if p.page_index_0 == want:
                    return p
        return pages[0]

    def create_from_staged_file(
        self,
        staged_path: str,
        *,
        tracks: Optional[List[str]] = None,
        pages_spec: str = "1",
        source_filename: str = "",
        batch_id: str = "",
    ) -> RecognitionJob:
        ensure_license()
        p = Path(staged_path).expanduser()
        if not p.is_file():
            raise FileNotFoundError(f"文件不存在: {p}")
        info = inspect_media(p)
        req = _normalize_tracks(tracks)
        rid = uuid4().hex
        work = persist.job_dir(self.jobs_root, rid)
        work.mkdir(parents=True, exist_ok=True)
        if str(info["media_type"]) in _CAD_MEDIA:
            page_1based = 1
            total_pages = 1
            if pages_spec and pages_spec.strip() not in ("", "1"):
                page = self._resolve_page_for_job(str(p), work, pages_spec=pages_spec or "1")
                page_1based = page.page_1based
                total_pages = page.total_pages
            image_path = str(p.resolve())
        else:
            page = self._resolve_page_for_job(str(p), work, pages_spec=pages_spec or "1")
            image_path = str(page.raster_path)
            page_1based = page.page_1based
            total_pages = page.total_pages
        now = datetime.now(timezone.utc).isoformat()
        job = RecognitionJob(
            recognition_id=rid,
            status=RecognitionStatus.PENDING,
            source_filename=source_filename or info["filename"],
            media_type=str(info["media_type"]),
            source_path=str(p),
            image_path=image_path,
            page_1based=page_1based,
            total_pages=total_pages,
            pages_spec=pages_spec or "1",
            requested_tracks=req,
            tracks={t: TrackStatus.PENDING.value for t in req},
            batch_id=str(batch_id or ""),
            created_at=now,
        )
        persist.save_job(self.jobs_root, job)
        return job

    def create_from_prt_group(
        self,
        batch_upload_id: str,
        group: dict,
        *,
        tracks: Optional[List[str]] = None,
        pages_spec: str = "1",
        batch_id: str = "",
    ) -> RecognitionJob:
        ensure_license()
        meta = self._staging.get_batch_staged_meta(batch_upload_id)
        files = meta.get("files") or []
        if not files:
            raise FileNotFoundError(f"批量暂存无有效文件: {batch_upload_id}")
        drawing_path, model_paths = resolve_group_paths(files, group)
        info = inspect_media(drawing_path)
        req = _normalize_tracks(tracks)
        rid = uuid4().hex
        work = persist.job_dir(self.jobs_root, rid)
        work.mkdir(parents=True, exist_ok=True)
        if str(info["media_type"]) in _CAD_MEDIA:
            page_1based = 1
            total_pages = 1
            if pages_spec and pages_spec.strip() not in ("", "1"):
                page = self._resolve_page_for_job(drawing_path, work, pages_spec=pages_spec or "1")
                page_1based = page.page_1based
                total_pages = page.total_pages
            image_path = str(Path(drawing_path).resolve())
        else:
            page = self._resolve_page_for_job(drawing_path, work, pages_spec=pages_spec or "1")
            image_path = str(page.raster_path)
            page_1based = page.page_1based
            total_pages = page.total_pages
        filename = str(
            group.get("drawing_filename") or group.get("model_filename") or Path(drawing_path).name
        )
        now = datetime.now(timezone.utc).isoformat()
        job = RecognitionJob(
            recognition_id=rid,
            status=RecognitionStatus.PENDING,
            source_filename=filename,
            media_type=str(info["media_type"]),
            source_path=str(drawing_path),
            image_path=image_path,
            page_1based=page_1based,
            total_pages=total_pages,
            pages_spec=pages_spec or "1",
            requested_tracks=req,
            tracks={t: TrackStatus.PENDING.value for t in req},
            prt_model_path=model_paths[0] if model_paths else "",
            prt_model_paths=list(model_paths),
            prt_group_id=str(group.get("group_id") or ""),
            batch_id=str(batch_id or ""),
            created_at=now,
        )
        persist.save_job(self.jobs_root, job)
        return job

    def create_batch(
        self,
        *,
        items: Optional[List[Dict[str, Any]]] = None,
        prt_groups: Optional[List[Dict[str, Any]]] = None,
        batch_upload_id: str = "",
        file_indices: Optional[List[int]] = None,
        tracks: Optional[List[str]] = None,
        pages_spec: str = "1",
    ) -> RecognitionBatch:
        """薄编排：循环 create + schedule，不改 worker。

        支持三种来源（可组合）：
        - ``items``: [{staged_path, pages?, source_filename?}, ...]
        - ``prt_groups``: [{batch_upload_id?, prt_group, pages?}, ...]
        - ``batch_upload_id`` (+ 可选 ``file_indices``): 展开暂存批中的文件
        """
        ensure_license()
        req = _normalize_tracks(tracks)
        max_n = max(1, int(getattr(self.cfg, "recognition_batch_max_jobs", 50) or 50))
        work_items: List[Dict[str, Any]] = []

        for it in items or []:
            if not isinstance(it, dict):
                continue
            path = str(it.get("staged_path") or "").strip()
            if not path:
                continue
            work_items.append(
                {
                    "kind": "file",
                    "staged_path": path,
                    "pages": str(it.get("pages") or pages_spec or "1"),
                    "source_filename": str(it.get("source_filename") or ""),
                }
            )

        for pg in prt_groups or []:
            if not isinstance(pg, dict):
                continue
            group = pg.get("prt_group") if isinstance(pg.get("prt_group"), dict) else pg
            bu = str(pg.get("batch_upload_id") or batch_upload_id or "").strip()
            if not bu or not group:
                continue
            work_items.append(
                {
                    "kind": "prt",
                    "batch_upload_id": bu,
                    "prt_group": group,
                    "pages": str(pg.get("pages") or pages_spec or "1"),
                }
            )

        bu = str(batch_upload_id or "").strip()
        if bu:
            meta = self._staging.get_batch_staged_meta(bu)
            files = list(meta.get("files") or [])
            indices = file_indices
            if indices is None:
                indices = list(range(len(files)))
            for idx in indices:
                try:
                    i = int(idx)
                except (TypeError, ValueError):
                    continue
                if i < 0 or i >= len(files):
                    work_items.append(
                        {
                            "kind": "file",
                            "staged_path": "",
                            "pages": pages_spec or "1",
                            "source_filename": "",
                            "pre_error": f"file_indices 越界: {i}",
                        }
                    )
                    continue
                fmeta = files[i] if isinstance(files[i], dict) else {}
                work_items.append(
                    {
                        "kind": "file",
                        "staged_path": str(fmeta.get("staged_path") or ""),
                        "pages": pages_spec or "1",
                        "source_filename": str(fmeta.get("filename") or fmeta.get("source_filename") or ""),
                        "file_index": i,
                    }
                )

        if not work_items:
            raise ValueError("batch 无有效任务项（需 items / prt_groups / batch_upload_id）")
        if len(work_items) > max_n:
            raise ValueError(f"单批最多 {max_n} 个任务，当前 {len(work_items)}")

        batch_id = uuid4().hex
        now = datetime.now(timezone.utc).isoformat()
        batch_items: List[Dict[str, Any]] = []
        recognition_ids: List[str] = []

        for wi in work_items:
            entry: Dict[str, Any] = {
                "kind": wi.get("kind") or "file",
                "staged_path": wi.get("staged_path") or "",
                "source_filename": wi.get("source_filename") or "",
                "pages": wi.get("pages") or pages_spec or "1",
                "file_index": wi.get("file_index"),
                "recognition_id": "",
                "status": "pending",
                "error": "",
            }
            if wi.get("pre_error"):
                entry["status"] = "create_failed"
                entry["error"] = str(wi["pre_error"])
                batch_items.append(entry)
                continue
            try:
                if wi.get("kind") == "prt":
                    job = self.create_from_prt_group(
                        str(wi.get("batch_upload_id") or bu),
                        dict(wi.get("prt_group") or {}),
                        tracks=req,
                        pages_spec=str(wi.get("pages") or pages_spec or "1"),
                        batch_id=batch_id,
                    )
                else:
                    job = self.create_from_staged_file(
                        str(wi.get("staged_path") or ""),
                        tracks=req,
                        pages_spec=str(wi.get("pages") or pages_spec or "1"),
                        source_filename=str(wi.get("source_filename") or ""),
                        batch_id=batch_id,
                    )
                job = self.schedule(job)
                entry["recognition_id"] = job.recognition_id
                entry["source_filename"] = job.source_filename or entry["source_filename"]
                entry["status"] = job.status.value
                recognition_ids.append(job.recognition_id)
            except Exception as e:
                logger.exception("batch 子任务创建失败 batch=%s", batch_id)
                entry["status"] = "create_failed"
                entry["error"] = str(e)
            batch_items.append(entry)

        batch = RecognitionBatch(
            batch_id=batch_id,
            status=aggregate_batch_status([str(it.get("status") or "") for it in batch_items]),
            recognition_ids=recognition_ids,
            items=batch_items,
            requested_tracks=req,
            batch_upload_id=bu,
            created_at=now,
            updated_at=now,
        )
        if not recognition_ids:
            batch.status = RecognitionBatchStatus.FAILED
            batch.error_message = "全部子任务创建失败"
        persist.save_batch(self.jobs_root, batch)
        return batch

    def get_batch(self, batch_id: str, *, refresh: bool = True) -> Optional[RecognitionBatch]:
        batch = persist.load_batch(self.jobs_root, batch_id)
        if batch is None:
            return None
        if not refresh:
            return batch
        return self.refresh_batch(batch)

    def refresh_batch(self, batch: RecognitionBatch) -> RecognitionBatch:
        """聚合子 job 最新状态并回写 batch meta。"""
        updated_items: List[Dict[str, Any]] = []
        for it in batch.items:
            entry = dict(it)
            rid = str(entry.get("recognition_id") or "").strip()
            if not rid:
                if str(entry.get("status") or "") != "create_failed":
                    entry["status"] = "create_failed"
                updated_items.append(entry)
                continue
            job = self.get(rid)
            if job is None:
                entry["status"] = RecognitionStatus.FAILED.value
                entry["error"] = entry.get("error") or "子任务元数据缺失"
            else:
                entry["status"] = job.status.value
                entry["source_filename"] = job.source_filename or entry.get("source_filename") or ""
                if job.error_message:
                    entry["error"] = job.error_message
                entry["tracks"] = dict(job.tracks)
                entry["view_url"] = job.view_url or f"/recognize_agent/{rid}/"
            updated_items.append(entry)

        batch.items = updated_items
        batch.recognition_ids = [
            str(it.get("recognition_id") or "")
            for it in updated_items
            if str(it.get("recognition_id") or "").strip()
        ]
        batch.status = aggregate_batch_status([str(it.get("status") or "") for it in updated_items])
        batch.updated_at = datetime.now(timezone.utc).isoformat()
        persist.save_batch(self.jobs_root, batch)
        return batch

    def get(self, recognition_id: str) -> Optional[RecognitionJob]:
        job = persist.load_job(self.jobs_root, recognition_id)
        if job is None:
            return None
        self._refresh_job_status(job)
        return job

    def _track_settled(self, st: str) -> bool:
        return st in (TrackStatus.DONE.value, TrackStatus.FAILED.value, TrackStatus.SKIPPED.value)

    def _refresh_job_status(self, job: RecognitionJob) -> None:
        for t in job.requested_tracks:
            if t not in job.tracks:
                job.tracks[t] = TrackStatus.PENDING.value
        all_ok = all(self._track_settled(job.tracks.get(t, TrackStatus.PENDING.value)) for t in job.requested_tracks)
        any_fail = any(job.tracks.get(t) == TrackStatus.FAILED.value for t in job.requested_tracks)
        if any_fail:
            job.status = RecognitionStatus.FAILED
        elif all_ok:
            job.status = RecognitionStatus.COMPLETED
        else:
            job.status = RecognitionStatus.RUNNING

    def schedule(self, job: RecognitionJob) -> RecognitionJob:
        job.status = RecognitionStatus.RUNNING
        for t in job.requested_tracks:
            job.tracks[t] = TrackStatus.PENDING.value
        persist.save_job(self.jobs_root, job)
        if self._arq_enabled():
            from drawing_review_service.recognition.arq_client import enqueue_recognition_track

            for t in job.requested_tracks:
                enqueue_recognition_track(self.cfg.redis_url, self.cfg.recognition_queue_name, job.recognition_id, t)
        else:
            for t in job.requested_tracks:
                self.run_track(job.recognition_id, t)
            job = self.get(job.recognition_id) or job
        return job

    def _arq_enabled(self) -> bool:
        return bool(self.cfg.queue_enabled and self.cfg.redis_url)

    def run_track(self, recognition_id: str, track: str) -> None:
        if not persist.claim_track_running(self.jobs_root, recognition_id, track):
            logger.info("识图轨跳过（已在运行或已结束） %s track=%s", recognition_id, track)
            return
        job = persist.load_job(self.jobs_root, recognition_id)
        if job is None:
            logger.error("识图任务不存在 %s", recognition_id)
            return
        meta = self._meta_for_run(job)
        try:
            if track == "text":
                payload = run_text_track(self.cfg, meta)
            elif track == "annotation":
                payload = run_annotation_track(self.cfg, meta)
            else:
                raise ValueError(f"未知轨: {track}")
            persist.write_track_result(
                self.jobs_root,
                recognition_id,
                track,
                status=TrackStatus.DONE,
                payload=payload,
            )
            j = persist.load_job(self.jobs_root, recognition_id)
            if j and payload.get("image_path"):
                j.image_path = str(payload.get("image_path") or j.image_path)
                persist.save_job(self.jobs_root, j)
        except Exception as e:
            logger.exception("识图轨失败 %s track=%s", recognition_id, track)
            persist.write_track_result(
                self.jobs_root,
                recognition_id,
                track,
                status=TrackStatus.FAILED,
                payload={},
                error=str(e),
            )
        persist.refresh_and_save_status(self.jobs_root, recognition_id)

    def get_track_result(self, recognition_id: str, track: str) -> Dict[str, Any]:
        job = self.get(recognition_id)
        if job is None:
            raise FileNotFoundError("任务不存在")
        if track not in VALID_TRACKS:
            raise ValueError("无效 track")
        st = job.tracks.get(track, TrackStatus.SKIPPED.value)
        if track not in job.requested_tracks:
            return {"track": track, "status": TrackStatus.SKIPPED.value, "payload": {}}
        if st not in (TrackStatus.DONE.value, TrackStatus.FAILED.value):
            raise ValueError(f"轨尚未完成: {st}")
        data = persist.read_track_result(self.jobs_root, recognition_id, track)
        if data is None:
            raise ValueError("结果文件缺失")
        return data

    def build_viewer_payload(self, recognition_id: str) -> Dict[str, Any]:
        job = self.get(recognition_id)
        if job is None:
            raise FileNotFoundError("任务不存在")
        merged: Dict[str, Any] = {
            "recognition_id": recognition_id,
            "source_filename": job.source_filename,
            "media_type": job.media_type,
            "page_1based": job.page_1based,
            "total_pages": job.total_pages,
            "source_path": job.source_path,
            "image_path": job.image_path,
            "tracks": dict(job.tracks),
            "track_errors": dict(job.track_errors),
            "status": job.status.value,
            "view_url": job.view_url or f"/recognize_agent/{recognition_id}/",
        }
        empty_text = {
            key: {"label": TEXT_AREA_LABELS[key], "count": 0, "items": [] if key != "technical_requirements" else []}
            for key in sorted(TEXT_AREA_TARGETS)
        }
        merged["text_areas"] = empty_text
        merged["annotations"] = {"total": 0, "by_attribute": [], "items": []}
        merged["parse_status"] = {
            "text": job.tracks.get("text", TrackStatus.SKIPPED.value),
            "annotations": job.tracks.get("annotation", TrackStatus.SKIPPED.value),
            "text_error": job.track_errors.get("text", ""),
            "annotations_error": job.track_errors.get("annotation", ""),
        }
        if job.tracks.get("text") == TrackStatus.DONE.value:
            tr = persist.read_track_result(self.jobs_root, recognition_id, "text")
            if tr and tr.get("payload"):
                p = tr["payload"]
                merged["text_areas"] = p.get("text_areas") or merged["text_areas"]
                merged["image_path"] = p.get("image_path") or merged["image_path"]
                merged["parse_artifacts"] = p.get("parse_artifacts") or p.get("artifacts") or {}
                merged["orientation"] = p.get("orientation")
                merged["page_size"] = p.get("page_size")
        if job.tracks.get("annotation") == TrackStatus.DONE.value:
            tr = persist.read_track_result(self.jobs_root, recognition_id, "annotation")
            if tr and tr.get("payload"):
                p = tr["payload"]
                merged["annotations"] = p.get("annotations") or merged["annotations"]
                if p.get("image_path"):
                    merged["image_path"] = p.get("image_path")
                arts = p.get("parse_artifacts") or p.get("artifacts") or {}
                merged.setdefault("parse_artifacts", {}).update(arts)
        merged["image_path"] = _viewer_image_path(job, merged)
        return merged

    def build_combined_result(self, recognition_id: str) -> Dict[str, Any]:
        job = self.get(recognition_id)
        if job is None:
            raise FileNotFoundError("任务不存在")
        out: Dict[str, Any] = {
            "recognition_id": recognition_id,
            "status": job.status.value,
            "view_url": job.view_url or f"/recognize_agent/{recognition_id}/",
            "tracks": {},
        }
        for t in job.requested_tracks:
            st = job.tracks.get(t, TrackStatus.PENDING.value)
            entry: Dict[str, Any] = {"status": st, "error": job.track_errors.get(t, "")}
            if st in (TrackStatus.DONE.value, TrackStatus.FAILED.value):
                raw = persist.read_track_result(self.jobs_root, recognition_id, t)
                if raw:
                    entry["payload"] = raw.get("payload") or {}
            out["tracks"][t] = entry
        return out
