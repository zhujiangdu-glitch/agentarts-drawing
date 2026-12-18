"""审核任务生命周期管理。

编排：解析轨与审核轨均可按 text / annotation 分拆；两轨都要时各自入队 ARQ，
避免文本审核结束后仍占同一 Worker 等待标注审核。
日志字段 job_id / stage / track 见 logging.job_context。
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple
from uuid import uuid4

from drawing_review_service.audit.clients import LlmClient, VlmClient
from drawing_review_service.auth.ownership import JobCreator, apply_creator_to_job
from drawing_review_service.audit.dispatcher import AuditDispatcher
from drawing_review_service.audit.example_merge import ExampleMergeConfig
from drawing_review_service.config.loader import ReviewServiceConfig
from drawing_review_service.logging.job_context import job_logger, job_logger_for
from drawing_review_service.models.parse_state import (
    AuditTrackState,
    FriendlyReminderState,
    ParseTrackState,
    _as_sec,
    iso_elapsed_sec,
)
from drawing_review_service.models.schemas import (
    AuditResult,
    JobStatus,
    ReviewJob,
    ReviewReport,
    RuleType,
    TextAreaData,
    UnifiedDrawingModel,
    utc_now_iso,
)
from drawing_review_service.models.rule_model import (
    RuleCategory,
    StructuredRule,
    REVIEW_AREA_DRAWING,
)

from drawing_review_service.rules.drawing_format import (
    filter_rule_ids_by_drawing_format,
    job_drawing_format,
)
# 结构化代码审核支持的文本区（不含 technical_requirements）
_STRUCTURED_TEXT_AREAS = frozenset({"title_block", "bom", "revisions"})
from pipeline_shared.license_guard import ensure_license
from drawing_review_service.parse.input_resolver import ResolvedPage, inspect_media, resolve_pages
from drawing_review_service.parse.prt_grouping import (
    auto_group_prt_files,
    model_pool_for_batch,
    normalize_prt_groups,
    resolve_group_paths,
)
from drawing_review_service.parse.dimension_client import client_from_review_config
from drawing_review_service.parse.page_orientation import (
    extract_orientation_artifacts,
    normalize_page_orientation,
    parse_image_path_from_job_work_dir,
)
from drawing_review_service.parse.orchestrator import (
    parse_annotations_only,
    parse_drawing,
    parse_text_only,
)
from drawing_review_service.parse.text_parse_status import (
    assess_text_parse_outcome,
    text_area_has_content,
    text_parse_pipeline_finished,
)
from drawing_review_service.rules.registry import RuleRegistry

logger = logging.getLogger(__name__)


def _cad_elapsed_from_artifacts(art: Optional[Dict[str, Any]]) -> float:
    if not art:
        return 0.0
    return _as_sec(art.get("cad_elapsed_sec"))


def _load_prt_model_paths(data: dict) -> List[str]:
    paths = [str(p).strip() for p in (data.get("prt_model_paths") or []) if str(p).strip()]
    primary = str(data.get("prt_model_path") or "").strip()
    if not paths and primary:
        paths = [primary]
    elif primary and primary not in paths:
        paths.insert(0, primary)
    return paths


def _job_data_is_eval(data: dict) -> bool:
    """与 API ``_is_eval_job`` 对齐的 dict 版，供列表扫描早筛。"""
    origin = str(data.get("origin") or "").strip().lower()
    if origin == "eval":
        return True
    tn = str(data.get("task_name") or "").strip()
    dn = str(data.get("display_name") or "").strip()
    if tn.startswith("eval:") or dn.startswith("eval:"):
        return True
    sp = str(data.get("source_path") or data.get("image_path") or "").replace("\\", "/")
    fn = str(data.get("source_filename") or "")
    if "/eval/datasets/" in sp:
        return True
    if fn in ("source.png", "source.jpg", "source.jpeg", "source.webp") and not tn and "/eval/" in sp:
        return True
    return False


def _raw_job_json_likely_eval(raw: bytes) -> bool:
    """字节级快筛：避免对海量评测 job.json 做完整 json.loads。"""
    if b'"origin": "eval"' in raw or b'"origin":"eval"' in raw:
        return True
    if b'"task_name": "eval:' in raw or b'"task_name":"eval:' in raw:
        return True
    if b'"display_name": "eval:' in raw or b'"display_name":"eval:' in raw:
        return True
    if b"/eval/datasets/" in raw:
        return True
    return False


class JobManager:
    def __init__(self, cfg: ReviewServiceConfig) -> None:
        self.cfg = cfg
        self.dimension_client = client_from_review_config(cfg)
        self.registry = RuleRegistry(cfg.rules_dir)
        cfg.jobs_dir.mkdir(parents=True, exist_ok=True)
        cfg.uploads_dir.mkdir(parents=True, exist_ok=True)
        self.staging_dir = cfg.data_dir / "staging"
        self.staging_dir.mkdir(parents=True, exist_ok=True)
        self._locks: dict[str, threading.RLock] = {}
        # Demo UI 默认不展示评测任务：只缓存「非 eval 的 job_id 列表」，每次仍读这批 job.json
        # （避免缓存整对象导致状态过期；也避免每次扫数万评测目录）
        self._ui_job_ids: Optional[List[str]] = None
        self._ui_job_ids_lock = threading.Lock()

    def _lock(self, job_id: str) -> threading.RLock:
        if job_id not in self._locks:
            self._locks[job_id] = threading.RLock()
        return self._locks[job_id]

    def _job_dir(self, job_id: str) -> Path:
        return self.cfg.jobs_dir / job_id

    @contextlib.contextmanager
    def _job_file_lock(self, job_id: str) -> Iterator[None]:
        from drawing_review_service.jobs.job_file_lock import job_json_lock

        with job_json_lock(self._job_dir(job_id)):
            with self._lock(job_id):
                yield

    def _read_job_dict_unsafe(self, job_id: str) -> Optional[dict]:
        """读取 job.json；调用方须已持有 _job_file_lock。"""
        p = self._job_dir(job_id) / "job.json"
        if not p.is_file():
            return None
        text = p.read_text(encoding="utf-8").strip()
        if not text:
            raise ValueError("job.json 为空")
        return json.loads(text)

    def _write_job_unsafe(self, job: ReviewJob) -> None:
        """写入 job.json；调用方须已持有 _job_file_lock。"""
        from drawing_review_service.jobs.job_file_lock import atomic_write_text

        d = self._job_dir(job.job_id)
        d.mkdir(parents=True, exist_ok=True)
        job.updated_at = utc_now_iso()
        payload = json.dumps(job.to_dict(), ensure_ascii=False, indent=2)
        atomic_write_text(d / "job.json", payload)

    def _save_job(self, job: ReviewJob) -> None:
        job_path = self._job_dir(job.job_id) / "job.json"
        is_new = not job_path.is_file()
        with self._job_file_lock(job.job_id):
            self._write_job_unsafe(job)
        if is_new and str(getattr(job, "origin", "") or "").strip().lower() != "eval":
            self.register_ui_job_id(job.job_id)

    def _read_job_json(self, job_id: str) -> Optional[dict]:
        last_err: Exception | None = None
        for attempt in range(5):
            with self._job_file_lock(job_id):
                try:
                    return self._read_job_dict_unsafe(job_id)
                except json.JSONDecodeError as e:
                    last_err = e
                except ValueError as e:
                    last_err = e
            if attempt < 4:
                time.sleep(0.05 * (attempt + 1))
        logger.warning("读取 job.json 失败 job=%s: %s", job_id, last_err)
        return None

    def _load_job_unsafe(self, job_id: str) -> Optional[ReviewJob]:
        """从磁盘加载任务；调用方须已持有 _job_file_lock。"""
        data = self._read_job_dict_unsafe(job_id)
        if data is None:
            return None
        return self._job_from_data(data)

    def _get_job_with_retry(self, job_id: str, attempts: int = 8) -> Optional[ReviewJob]:
        for i in range(attempts):
            job = self.get_job(job_id)
            if job is not None:
                return job
            time.sleep(0.08 * (i + 1))
        return None

    def stage_upload(self, content: bytes, filename: str) -> dict:
        batch = self.stage_upload_batch([(content, filename)])
        f0 = batch["files"][0]
        return {
            "upload_id": batch["batch_upload_id"],
            "batch_upload_id": batch["batch_upload_id"],
            "filename": f0["filename"],
            "media_type": f0["media_type"],
            "page_count": f0["page_count"],
            "staged_path": f0["staged_path"],
            "file_count": 1,
            "files": batch["files"],
        }

    def stage_upload_batch(self, items: List[tuple]) -> dict:
        """暂存多个图纸文件，返回 batch_upload_id 与文件清单。"""
        from drawing_review_service.parse.input_resolver import CAD_SOURCE_EXTENSIONS, IMAGE_EXTENSIONS, inspect_media

        if not items:
            raise ValueError("至少需要一个文件")

        batch_upload_id = uuid4().hex
        dest_dir = self.staging_dir / batch_upload_id
        dest_dir.mkdir(parents=True, exist_ok=True)
        entries: List[dict] = []
        skipped: List[str] = []
        used_names: set[str] = set()

        for content, filename in items:
            raw = (filename or "upload").replace("\\", "/").lstrip("/")
            base = Path(raw).name
            if not base:
                continue
            suf = Path(base).suffix.lower()
            if suf != ".pdf" and suf not in IMAGE_EXTENSIONS and suf not in CAD_SOURCE_EXTENSIONS:
                skipped.append(base)
                continue

            stem, ext = Path(base).stem, Path(base).suffix
            candidate = base
            n = 1
            while candidate in used_names:
                candidate = f"{stem}_{n}{ext}"
                n += 1
            used_names.add(candidate)

            dest_path = dest_dir / candidate
            dest_path.write_bytes(content)
            crypto_meta: dict = {}
            try:
                from drawing_review_service.parse.file_crypto_client import maybe_decrypt_staged_file

                crypto_meta = maybe_decrypt_staged_file(self.cfg, dest_path)
                work_path = Path(str(crypto_meta.get("staged_path") or dest_path))
            except Exception as e:
                # 配置开启时解密失败应阻断，避免密文进入 CAD
                if bool(getattr(self.cfg, "file_crypto_enabled", False)):
                    skipped.append(f"{base}(decrypt_failed)")
                    dest_path.unlink(missing_ok=True)
                    import logging as _logging

                    _logging.getLogger(__name__).error("file_crypto 失败，跳过 %s: %s", base, e)
                    continue
                work_path = dest_path
            try:
                info = inspect_media(work_path)
            except (ValueError, FileNotFoundError):
                skipped.append(base)
                dest_path.unlink(missing_ok=True)
                if work_path != dest_path:
                    work_path.unlink(missing_ok=True)
                continue
            entry = {
                "filename": info["filename"],
                "staged_path": str(work_path),
                "media_type": info["media_type"],
                "page_count": info["page_count"],
            }
            if crypto_meta.get("file_crypto"):
                entry["ciphertext_path"] = crypto_meta.get("ciphertext_path") or str(dest_path)
                entry["encrypted"] = bool(crypto_meta.get("encrypted"))
                entry["decrypt_ms"] = int(crypto_meta.get("decrypt_ms") or 0)
                if crypto_meta.get("kind"):
                    entry["crypto_kind"] = crypto_meta.get("kind")
            entries.append(entry)

        if not entries:
            shutil.rmtree(dest_dir, ignore_errors=True)
            raise ValueError("没有可识别的图纸文件（支持 PDF、DWG/PRT 与常见图像格式）")

        meta = {
            "batch_upload_id": batch_upload_id,
            "files": entries,
            "skipped": skipped,
            "file_count": len(entries),
        }
        meta.update(auto_group_prt_files(entries))
        (dest_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return meta

    def save_prt_groups(
        self,
        batch_upload_id: str,
        groups: List[dict],
        *,
        excluded_indices: Optional[List[int]] = None,
    ) -> dict:
        """保存用户编辑后的 PRT 分组到暂存 meta。"""
        meta = self.get_batch_staged_meta(batch_upload_id)
        files = meta.get("files") or []
        excluded = [int(x) for x in (excluded_indices if excluded_indices is not None else meta.get("prt_excluded_file_indices") or []) if isinstance(x, int)]
        meta["prt_excluded_file_indices"] = excluded
        meta["prt_groups"] = normalize_prt_groups(files, groups, excluded_indices=excluded)
        meta["model_pool"] = model_pool_for_batch(files, meta["prt_groups"], excluded_indices=excluded)
        meta_path = self.staging_dir / batch_upload_id / "meta.json"
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return meta

    def append_staged_file(self, batch_upload_id: str, content: bytes, filename: str) -> dict:
        """向已有批量暂存追加文件（如补充上传 3D 模型）。"""
        meta = self.get_batch_staged_meta(batch_upload_id)
        dest_dir = self.staging_dir / batch_upload_id
        from drawing_review_service.parse.input_resolver import CAD_SOURCE_EXTENSIONS, IMAGE_EXTENSIONS, inspect_media

        raw = (filename or "upload").replace("\\", "/").lstrip("/")
        base = Path(raw).name
        if not base:
            raise ValueError("文件名无效")
        suf = Path(base).suffix.lower()
        if suf != ".pdf" and suf not in IMAGE_EXTENSIONS and suf not in CAD_SOURCE_EXTENSIONS:
            raise ValueError(f"不支持的文件类型: {base}")

        used = {str(f.get("filename") or "") for f in (meta.get("files") or [])}
        stem, ext = Path(base).stem, Path(base).suffix
        candidate = base
        n = 1
        while candidate in used:
            candidate = f"{stem}_{n}{ext}"
            n += 1

        dest_path = dest_dir / candidate
        dest_path.write_bytes(content)
        crypto_meta: dict = {}
        try:
            from drawing_review_service.parse.file_crypto_client import maybe_decrypt_staged_file

            crypto_meta = maybe_decrypt_staged_file(self.cfg, dest_path)
            work_path = Path(str(crypto_meta.get("staged_path") or dest_path))
        except Exception as e:
            if bool(getattr(self.cfg, "file_crypto_enabled", False)):
                raise ValueError(f"文件解密失败: {base}: {e}") from e
            work_path = dest_path
        info = inspect_media(work_path)
        file_entry = {
            "filename": info["filename"],
            "staged_path": str(work_path),
            "media_type": info["media_type"],
            "page_count": info["page_count"],
        }
        if crypto_meta.get("file_crypto"):
            file_entry["ciphertext_path"] = crypto_meta.get("ciphertext_path") or str(dest_path)
            file_entry["encrypted"] = bool(crypto_meta.get("encrypted"))
            file_entry["decrypt_ms"] = int(crypto_meta.get("decrypt_ms") or 0)
            if crypto_meta.get("kind"):
                file_entry["crypto_kind"] = crypto_meta.get("kind")
        meta.setdefault("files", []).append(file_entry)
        meta["file_count"] = len(meta["files"])
        grouping = auto_group_prt_files(meta["files"])
        # 保留用户已编辑分组时，仅更新 pool / non_prt；若尚无分组则全量写入
        prt_count = sum(1 for f in meta["files"] if f.get("media_type") == "prt")
        meta["has_prt"] = prt_count > 0
        meta["prt_file_count"] = prt_count
        if meta.get("prt_groups"):
            excluded = meta.get("prt_excluded_file_indices") or []
            meta["model_pool"] = model_pool_for_batch(
                meta["files"], meta["prt_groups"], excluded_indices=excluded
            )
            meta["non_prt_file_indices"] = grouping["non_prt_file_indices"]
        else:
            meta.update(grouping)
        (dest_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return meta

    def get_batch_staged_meta(self, batch_upload_id: str) -> dict:
        meta_path = self.staging_dir / batch_upload_id / "meta.json"
        if not meta_path.is_file():
            raise FileNotFoundError(f"批量上传暂存不存在或已过期: {batch_upload_id}")
        return json.loads(meta_path.read_text(encoding="utf-8"))

    def get_staged_path(self, upload_id: str) -> Path:
        """兼容单文件 upload_id（即 batch_upload_id）。"""
        meta = self.get_batch_staged_meta(upload_id)
        if not meta.get("files"):
            raise FileNotFoundError(f"上传暂存不存在或已过期: {upload_id}")
        return Path(meta["files"][0]["staged_path"])

    def _job_from_data(self, data: dict, *, refresh: bool = True) -> ReviewJob:
        from drawing_review_service.models.schemas import ReviewReport

        job = ReviewJob(
            job_id=data["job_id"],
            image_path=data["image_path"],
            rule_ids=data["rule_ids"],
            package_ids=list(data.get("package_ids") or []),
            status=JobStatus(data["status"]),
            work_dir=data.get("work_dir") or "",
            error_message=data.get("error_message") or "",
            source_path=data.get("source_path") or data["image_path"],
            source_filename=data.get("source_filename") or Path(data["image_path"]).name,
            media_type=data.get("media_type") or "image",
            page_1based=int(data.get("page_1based") or 1),
            total_pages=int(data.get("total_pages") or 1),
            batch_id=data.get("batch_id") or "",
            prt_model_path=str(data.get("prt_model_path") or "").strip(),
            prt_model_paths=_load_prt_model_paths(data),
            prt_group_id=str(data.get("prt_group_id") or "").strip(),
            task_name=str(data.get("task_name") or ""),
            origin=str(data.get("origin") or "ui").strip().lower() or "ui",
            parse_status=ParseTrackState.from_dict(data.get("parse_status")),
            audit_status=AuditTrackState.from_dict(data.get("audit_status")),
            friendly_reminder=FriendlyReminderState.from_dict(data.get("friendly_reminder")),
            created_by_user_id=str(data.get("created_by_user_id") or "").strip(),
            created_by_user_code=str(data.get("created_by_user_code") or "").strip(),
            created_by_user_name=str(data.get("created_by_user_name") or "").strip(),
            created_at=data.get("created_at") or "",
            updated_at=data.get("updated_at") or "",
        )
        if data.get("drawing"):
            job.drawing = UnifiedDrawingModel.from_dict(data["drawing"])
        if data.get("report"):
            job.report = ReviewReport.from_dict(data["report"])
        job.pending_rule_ids = [str(x) for x in (data.get("pending_rule_ids") or []) if str(x).strip()]
        job.pending_package_ids = [str(x) for x in (data.get("pending_package_ids") or []) if str(x).strip()]
        if data.get("pending_report"):
            job.pending_report = ReviewReport.from_dict(data["pending_report"])
        if not job.work_dir:
            job.work_dir = str(self._job_dir(job.job_id))
        if refresh:
            self._refresh_drawing_and_parse_status(job)
        return job

    def get_job(self, job_id: str) -> Optional[ReviewJob]:
        data = self._read_job_json(job_id)
        if data is None:
            return None
        return self._job_from_data(data, refresh=True)

    def _track_settled(self, st: str) -> bool:
        return st in ("done", "failed", "skipped")

    def _reconcile_parse_status_from_drawing(self, job: ReviewJob) -> None:
        """根据磁盘上的 unified_drawing 修正内存中的 parse_status（不写盘）。"""
        if job.drawing is None:
            return
        ps = job.parse_status
        art = job.drawing.parse_artifacts or {}
        if ps.annotations in ("running", "pending") and job.drawing.annotations:
            ps.annotations = "done"
            ps.annotations_error = ""
        text_st, text_err = assess_text_parse_outcome(job.drawing.text_areas, art)
        if ps.text in ("running", "pending", "done"):
            if text_st == "failed":
                ps.text = "failed"
                ps.text_error = text_err
            elif text_st == "done" and ps.text in ("running", "pending"):
                # 后台文本轨：空四块且无 merged.json 等抽取产物时勿提前标 done
                # （CAD text.json 不是完成标志，PRT/DWG 标注轨都会先写入）
                if text_area_has_content(job.drawing.text_areas) or text_parse_pipeline_finished(art):
                    ps.text = "done"
                    if text_err:
                        ps.text_error = text_err

    def _refresh_drawing_and_parse_status(self, job: ReviewJob) -> None:
        """优先从 unified_drawing.json 加载最新解析结果，并修正 parse_status。"""
        disk = self._load_drawing_from_disk(job)
        if disk is not None:
            job.drawing = disk
        elif job.drawing is None:
            job.drawing = self._load_drawing_from_disk(job)
        self._reconcile_parse_status_from_drawing(job)

    def _wait_parse_tracks(
        self,
        job: ReviewJob,
        rule_ids: List[str],
        *,
        timeout_sec: float = 7200,
        poll_interval: float = 1.0,
    ) -> ReviewJob:
        """审核前只等待「规则需要的解析轨」进入终态。

        规则不需要的轨（含后台预跑）不阻塞审核；该轨失败也不会卡住当次审核。
        """
        need_text, need_ann = self._rule_parse_needs(rule_ids)
        if not need_text and not need_ann:
            return job

        log = job_logger_for(__name__, job, stage="parse")
        log.info(
            "等待解析完成后再审核（需文本四块=%s，需标注=%s，超时=%ds）",
            need_text,
            need_ann,
            int(timeout_sec),
        )
        deadline = time.monotonic() + timeout_sec
        last_progress_log = 0.0

        while time.monotonic() < deadline:
            fresh = self.get_job(job.job_id)
            if fresh is None:
                break
            job = fresh
            ps = job.parse_status
            text_ok = not need_text or self._track_settled(ps.text)
            ann_ok = not need_ann or self._track_settled(ps.annotations)
            if text_ok and ann_ok:
                log.info("解析轨已结束 text=%s annotations=%s", ps.text, ps.annotations)
                return job

            now = time.monotonic()
            if now - last_progress_log >= 30:
                waiting: List[str] = []
                if need_text and ps.text in ("running", "pending"):
                    waiting.append("文本四块")
                if need_ann and ps.annotations in ("running", "pending"):
                    waiting.append("标注")
                if waiting:
                    log.info("仍在等待：%s", "、".join(waiting))
                last_progress_log = now
            time.sleep(poll_interval)

        log.warning("等待解析超时（%ds），将按当前状态继续", int(timeout_sec))
        return self.get_job(job.job_id) or job

    def _unified_drawing_path(self, job: ReviewJob) -> Path:
        if job.drawing and job.drawing.parse_artifacts.get("unified_model"):
            return Path(job.drawing.parse_artifacts["unified_model"])
        work = job.work_dir or str(self._job_dir(job.job_id))
        return Path(work) / "parse" / "unified_drawing.json"

    def _hydrate_text_areas_from_merged(self, drawing: UnifiedDrawingModel) -> UnifiedDrawingModel:
        """DWG 旧版 pipeline 曾把 merged 包装层写入 unified，导致四块为空；从 merged.json 补全。"""
        ta = drawing.text_areas
        if (
            ta.title_block
            or ta.bom
            or ta.revisions
            or ta.additional_block
            or ta.technical_requirements
        ):
            return drawing
        merged_path = (drawing.parse_artifacts or {}).get("merged_json")
        if not merged_path:
            return drawing
        path = Path(str(merged_path)).expanduser()
        if not path.is_file():
            return drawing
        try:
            from text_extract_service.pipeline.runner import _merged_to_text_areas

            raw = json.loads(path.read_text(encoding="utf-8"))
            hydrated = _merged_to_text_areas(raw)
            if (
                hydrated.title_block
                or hydrated.bom
                or hydrated.revisions
                or hydrated.additional_block
                or hydrated.technical_requirements
            ):
                drawing.text_areas = hydrated
        except Exception as e:
            logger.warning("从 merged.json 补全 text_areas 失败: %s", e)
        return drawing

    def _load_drawing_from_disk(self, job: ReviewJob) -> Optional[UnifiedDrawingModel]:
        path = self._unified_drawing_path(job)
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            drawing = UnifiedDrawingModel.from_dict(data)
            return self._hydrate_text_areas_from_merged(drawing)
        except Exception as e:
            logger.warning("加载 unified_drawing 失败 job=%s: %s", job.job_id, e)
            return None

    def has_parse_cache(self, job: ReviewJob) -> bool:
        if job.drawing is not None:
            return True
        return self._unified_drawing_path(job).is_file()

    def _ensure_drawing_loaded(self, job: ReviewJob) -> Optional[UnifiedDrawingModel]:
        if job.drawing is None:
            job.drawing = self._load_drawing_from_disk(job)
        return job.drawing

    def _validate_parse_for_rules(self, job: ReviewJob, rule_ids: List[str]) -> None:
        need_text, need_ann = self._rule_parse_needs(rule_ids)
        ps = job.parse_status
        if need_text and ps.text != "done":
            raise ValueError("文本区域解析尚未完成，无法重新审核（请等待解析完成）")
        if need_ann and ps.annotations != "done":
            raise ValueError("YOLO 标注解析尚未完成，无法重新审核（请等待解析完成）")
        if not self._ensure_drawing_loaded(job):
            raise ValueError("未找到解析缓存，请先完成一次完整解析")

    def _begin_rerun(
        self,
        job: ReviewJob,
        rule_ids: List[str],
        package_ids: Optional[List[str]] = None,
    ) -> ReviewJob:
        """重跑开始：旧报告保持不动，新结果写入 pending_*，成功后再替换。"""
        job.pending_rule_ids = list(rule_ids)
        if package_ids is not None:
            job.pending_package_ids = [str(x).strip() for x in package_ids if str(x).strip()]
        else:
            job.pending_package_ids = list(job.package_ids or [])
        job.pending_report = ReviewReport(
            overall_status="PASS",
            results=[],
            summary={"total_rules": 0, "passed": 0, "failed": 0},
        )
        job.error_message = ""
        self._save_job(job)
        return job

    def _commit_pending_rerun(self, job: ReviewJob) -> None:
        """重跑成功：用本次结果替换正式报告，并记下本次规则与规则包。"""
        if not job.pending_rule_ids and job.pending_report is None:
            return
        job.rule_ids = list(job.pending_rule_ids)
        job.package_ids = list(job.pending_package_ids)
        job.report = job.pending_report
        job.pending_rule_ids = []
        job.pending_package_ids = []
        job.pending_report = None

    def _discard_pending_rerun(self, job: ReviewJob) -> None:
        """重跑失败或中断：丢掉未提交结果，保留原报告。"""
        job.pending_rule_ids = []
        job.pending_package_ids = []
        job.pending_report = None

    def rerun_audit(
        self,
        job_id: str,
        rule_ids: Optional[List[str]] = None,
        package_ids: Optional[List[str]] = None,
    ) -> ReviewJob:
        """复用已持久化的解析结果，仅重新执行审核。

        进行中不改正式报告；全部轨成功后再用本次勾选规则的结果整份替换。
        中途失败则丢弃 pending，旧报告、rule_ids、package_ids 保持不变。
        """
        ensure_license()
        job = self.get_job(job_id)
        if job is None:
            raise KeyError(f"任务不存在: {job_id}")

        rules = list(rule_ids) if rule_ids is not None else list(job.rule_ids)
        if not rules:
            raise ValueError("请至少选择一条审核规则")

        self._validate_parse_for_rules(job, rules)
        job = self._begin_rerun(job, rules, package_ids=package_ids)
        return self.schedule_audit_tracks(job, rules)

    def clone_parse_and_audit(
        self,
        source_job_id: str,
        rule_ids: List[str],
        *,
        created_by: Optional[JobCreator] = None,
    ) -> ReviewJob:
        """[ASYNC] 克隆源任务的 parse/ 到新 job，仅入队审核（换规则包复用解析）。

        与 rerun_audit 的区别：不改写源 job，避免多 Eval Run 并发抢同一 job_id。
        上游：Eval 同数据集换「标题栏→明细栏」等细规则包；下游：schedule_audit_tracks。
        """
        src = self.get_job(source_job_id)
        if src is None:
            raise KeyError(f"任务不存在: {source_job_id}")
        rules = list(rule_ids or [])
        if not rules:
            raise ValueError("请至少选择一条审核规则")
        self._validate_parse_for_rules(src, rules)

        src_parse = Path(src.work_dir or str(self._job_dir(src.job_id))) / "parse"
        if not src_parse.is_dir() and not self.has_parse_cache(src):
            raise ValueError(f"源任务无解析缓存: {source_job_id}")

        job = ReviewJob.new(
            src.image_path,
            rules,
            source_path=src.source_path,
            source_filename=src.source_filename,
            media_type=src.media_type,
            page_1based=src.page_1based,
            total_pages=src.total_pages,
            batch_id=src.batch_id,
            task_name=src.task_name,
            package_ids=list(src.package_ids or []),
            origin=src.origin or "ui",
        )
        apply_creator_to_job(job, created_by, origin=job.origin)
        job.work_dir = str(self._job_dir(job.job_id))
        Path(job.work_dir).mkdir(parents=True, exist_ok=True)
        if src_parse.is_dir():
            shutil.copytree(src_parse, Path(job.work_dir) / "parse")
        job.parse_status = ParseTrackState.from_dict(src.parse_status.to_dict())
        job.drawing = self._load_drawing_from_disk(job) or src.drawing
        job.report = None
        job.error_message = ""
        job.status = JobStatus.PENDING
        self._save_job(job)
        job_logger_for(__name__, job, stage="audit").info(
            "克隆解析缓存 source=%s → 新 job，仅入队审核 rules=%d",
            source_job_id,
            len(rules),
        )
        return self.schedule_audit_tracks(job, rules)

    def resolve_text_coord_dirs(self, job: ReviewJob) -> List[Path]:
        """从 job 解析产物定位 text_coord page 或根目录。"""
        found: List[Path] = []
        art = (job.drawing.parse_artifacts if job.drawing else None) or {}
        for key in ("text_coord_dir", "text_output_dir"):
            raw = str(art.get(key) or "").strip()
            if not raw:
                continue
            p = Path(raw)
            if p.is_dir():
                found.append(p.resolve())
        work = Path(job.work_dir or str(self._job_dir(job.job_id)))
        for cand in (
            work / "parse" / "text_coord",
            work / "parse" / "text_coord" / "page_001",
        ):
            if cand.is_dir():
                found.append(cand.resolve())
        # 去重保序
        out: List[Path] = []
        seen = set()
        for p in found:
            s = str(p)
            if s not in seen:
                seen.add(s)
                out.append(p)
        return out

    def table_tag_for_job(self, job_id: str, *, write_stage4: bool = False) -> Dict[str, Any]:
        """旁路：复用 job 已有 crops，仅调用 text-extract Stage4a 打标；不改 unified/审核。"""
        from drawing_review_service.parse.text_extract_client import (
            TextExtractServiceError,
            call_table_tag_service,
        )

        job = self.get_job(job_id)
        if job is None:
            raise KeyError(f"任务不存在: {job_id}")
        dirs = self.resolve_text_coord_dirs(job)
        if not dirs:
            raise ValueError(f"任务无文本解析目录（text_coord）: {job_id}")

        # 优先用最深的 page_dir / 第一个可用根；若多个根则对每个调用并合并
        merged_tags: Dict[str, List[str]] = {}
        merged_crops: List[Dict[str, Any]] = []
        pages: List[Dict[str, Any]] = []
        fewshot_n = 0
        fewshot_enabled = False
        wall = 0.0
        errors: List[str] = []

        # 去重：若既有 text_coord 根又有 page_001，只取含 stage2 的最合适集合
        roots_to_call: List[Path] = []
        for d in dirs:
            if (d / "stage2_crops").is_dir():
                roots_to_call.append(d)
            elif any((p / "stage2_crops").is_dir() for p in d.glob("page_*")):
                roots_to_call.append(d)
        if not roots_to_call:
            roots_to_call = dirs[:1]

        # 同一 text_coord 根只调一次
        called: set = set()
        for root in roots_to_call:
            key = str(root)
            # 若 root 是 page_dir 且父 text_coord 已调用则跳过
            parent = root.parent
            if root.name.startswith("page_") and str(parent) in called:
                continue
            if key in called:
                continue
            called.add(key)
            if root.name.startswith("page_") and (parent / "page_001").is_dir():
                # 改调父根一次覆盖多页
                if str(parent) not in called and any(
                    (p / "stage2_crops").is_dir() for p in parent.glob("page_*")
                ):
                    called.add(str(parent))
                    root = parent
                    key = str(root)
            try:
                data = call_table_tag_service(
                    self.cfg,
                    root,
                    job_id=f"{job_id}-tag",
                    job_label=job.source_filename or job_id,
                    write_stage4=write_stage4,
                )
            except TextExtractServiceError as e:
                errors.append(str(e))
                continue
            fewshot_n = int(data.get("fewshot_n") or fewshot_n)
            fewshot_enabled = bool(data.get("fewshot_enabled"))
            wall += float(data.get("wall_sec") or 0)
            tags = data.get("tags_by_crop") or {}
            if isinstance(tags, dict):
                for k, v in tags.items():
                    merged_tags[str(k)] = [str(x) for x in (v or [])]
            for c in data.get("crops") or []:
                if isinstance(c, dict):
                    merged_crops.append(c)
            for p in data.get("pages") or []:
                if isinstance(p, dict):
                    pages.append(p)

        if not merged_crops and errors:
            raise ValueError("; ".join(errors))

        return {
            "job_id": job_id,
            "status": "done" if merged_crops or merged_tags else "failed",
            "tags_by_crop": merged_tags,
            "crops": merged_crops,
            "pages": pages,
            "fewshot_n": fewshot_n,
            "fewshot_enabled": fewshot_enabled,
            "wall_sec": round(wall, 3),
            "errors": errors,
            "text_coord_dirs": [str(x) for x in roots_to_call],
        }

    @staticmethod
    def _text_area_data_from_payload(payload: Any) -> TextAreaData:
        """把评测台 GT-E / {text_areas:…} 转成审核输入。"""
        raw = payload if isinstance(payload, dict) else {}
        ta = raw.get("text_areas") if isinstance(raw.get("text_areas"), dict) else raw
        tech = ta.get("technical_requirements")
        return TextAreaData(
            title_block=list(ta.get("title_block") or []),
            bom=list(ta.get("bom") or []),
            revisions=list(ta.get("revisions") or []),
            technical_requirements=list(tech) if isinstance(tech, list) else tech,
            additional_block=list(ta.get("additional_block") or []),
        )

    def create_and_audit_from_text_areas(
        self,
        source_path: str,
        rule_ids: List[str],
        text_areas: Dict[str, Any],
        *,
        pages_spec: Optional[str] = None,
        source_filename: str = "",
        task_name: str = "",
        origin: str = "eval",
    ) -> List[ReviewJob]:
        """[EVAL] 注入文本四块（GT-E），跳过解析，只入队审核。

        供评测台「真值送审」：不跑版面/打标/结构化推理，审核只消费字段真值。
        """
        ensure_license()
        rules = list(rule_ids or [])
        if not rules:
            raise ValueError("请至少选择一条审核规则")
        source_path = str(Path(source_path).expanduser().resolve())
        if not Path(source_path).is_file():
            raise FileNotFoundError(f"文件不存在: {source_path}")
        info = inspect_media(source_path)
        filename = source_filename or info["filename"]
        staging_work = self.staging_dir / "resolve" / uuid4().hex
        pages = resolve_pages(source_path, staging_work, pages_spec=pages_spec)
        ta = self._text_area_data_from_payload(text_areas)
        jobs: List[ReviewJob] = []
        for page in pages:
            job = self._init_job_for_page(
                page,
                rules,
                source_filename=filename,
                task_name=task_name,
                origin=origin or "eval",
            )
            job.drawing = UnifiedDrawingModel(
                drawing_id=job.job_id,
                image_path=page.raster_path,
                text_areas=ta,
                annotations=[],
                parse_artifacts={
                    "image_path": page.raster_path,
                    "gt_e_injected": "true",
                },
            )
            job.parse_status = ParseTrackState(text="done", annotations="skipped")
            job.parse_status.text_error = ""
            job.parse_status.annotations_error = ""
            self._persist_drawing(job)
            self._save_job(job)
            job_logger_for(__name__, job, stage="audit").info(
                "真值送审：已注入 GT-E 文本四块，跳过解析，仅入队审核 rules=%d",
                len(rules),
            )
            jobs.append(self.schedule_audit_tracks(job, rules))
        return jobs

    def create_and_audit_from_annotations(
        self,
        source_path: str,
        rule_ids: List[str],
        annotations: List[Dict[str, Any]],
        *,
        pages_spec: Optional[str] = None,
        source_filename: str = "",
        materialize_crops: bool = True,
        task_name: str = "",
        origin: str = "eval",
    ) -> List[ReviewJob]:
        """[EVAL] 注入标注真值（全量包转换结果），跳过解析，只入队审核。

        自然语言规则仍走 VLM（按 bbox 现裁切图）；结构化规则消费 vlm_json/content。
        """
        ensure_license()
        from drawing_review_service.models.schemas import _annotation_from_dict
        from drawing_review_service.parse.image_utils import save_bbox_crop

        rules = list(rule_ids or [])
        if not rules:
            raise ValueError("请至少选择一条审核规则")
        source_path = str(Path(source_path).expanduser().resolve())
        if not Path(source_path).is_file():
            raise FileNotFoundError(f"文件不存在: {source_path}")
        info = inspect_media(source_path)
        filename = source_filename or info["filename"]
        staging_work = self.staging_dir / "resolve" / uuid4().hex
        pages = resolve_pages(source_path, staging_work, pages_spec=pages_spec)
        raw_anns = [a for a in (annotations or []) if isinstance(a, dict)]
        jobs: List[ReviewJob] = []
        for page in pages:
            job = self._init_job_for_page(
                page,
                rules,
                source_filename=filename,
                task_name=task_name,
                origin=origin or "eval",
            )
            crops_dir = Path(job.work_dir) / "gt_ann_crops"
            built: List[Any] = []
            for i, row in enumerate(raw_anns):
                item = dict(row)
                aid = str(item.get("annotation_id") or f"gt_ann_{i:04d}")
                item["annotation_id"] = aid
                bbox = item.get("bbox")
                if (
                    materialize_crops
                    and isinstance(bbox, (list, tuple))
                    and len(bbox) >= 4
                    and page.raster_path
                ):
                    out = crops_dir / f"{aid}.png"
                    try:
                        crop = save_bbox_crop(page.raster_path, list(bbox), out)
                    except Exception:  # noqa: BLE001
                        crop = ""
                    if crop:
                        item["crop_path"] = crop
                built.append(_annotation_from_dict(item))
            job.drawing = UnifiedDrawingModel(
                drawing_id=job.job_id,
                image_path=page.raster_path,
                text_areas=TextAreaData(),
                annotations=built,
                parse_artifacts={
                    "image_path": page.raster_path,
                    "gt_ann_injected": "true",
                    "gt_ann_n": str(len(built)),
                },
            )
            job.parse_status = ParseTrackState(text="skipped", annotations="done")
            job.parse_status.text_error = ""
            job.parse_status.annotations_error = ""
            self._persist_drawing(job)
            self._save_job(job)
            job_logger_for(__name__, job, stage="audit").info(
                "标注真值送审：已注入 %d 条标注，跳过解析，仅入队审核 rules=%d",
                len(built),
                len(rules),
            )
            jobs.append(self.schedule_audit_tracks(job, rules))
        return jobs

    def delete_job(self, job_id: str) -> bool:
        d = self._job_dir(job_id)
        if not d.is_dir():
            return False
        shutil.rmtree(d)
        self._locks.pop(job_id, None)
        self.forget_ui_job_id(job_id)
        return True

    def delete_jobs(self, job_ids: List[str]) -> dict:
        deleted: List[str] = []
        missing: List[str] = []
        ids = [str(x).strip() for x in (job_ids or []) if str(x).strip()]
        if not ids:
            return {"deleted": deleted, "missing": missing, "count": 0}
        # 并行删目录：批量删时单线程 rmtree 体感很慢
        workers = max(1, min(8, len(ids)))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="job-del") as pool:
            futs = {pool.submit(self.delete_job, jid): jid for jid in ids}
            for fut in as_completed(futs):
                jid = futs[fut]
                try:
                    ok = bool(fut.result())
                except Exception:
                    logger.exception("删除任务失败 job_id=%s", jid)
                    ok = False
                if ok:
                    deleted.append(jid)
                else:
                    missing.append(jid)
        return {"deleted": deleted, "missing": missing, "count": len(deleted)}

    def invalidate_ui_jobs_cache(self) -> None:
        with self._ui_job_ids_lock:
            self._ui_job_ids = None

    def register_ui_job_id(self, job_id: str) -> None:
        """新建 UI 任务后登记，避免强依赖全盘重扫。"""
        jid = str(job_id or "").strip()
        if not jid:
            return
        with self._ui_job_ids_lock:
            if self._ui_job_ids is None:
                return
            self._ui_job_ids = [jid, *[x for x in self._ui_job_ids if x != jid]]

    def forget_ui_job_id(self, job_id: str) -> None:
        jid = str(job_id or "").strip()
        if not jid:
            return
        with self._ui_job_ids_lock:
            if self._ui_job_ids is None:
                return
            self._ui_job_ids = [x for x in self._ui_job_ids if x != jid]

    def _is_structured_rule(self, rule: object) -> bool:
        if isinstance(rule, StructuredRule):
            return True
        cat = getattr(rule, "rule_category", None)
        if cat == RuleCategory.STRUCTURED:
            return True
        return str(getattr(cat, "value", cat) or "").lower() == "structured"

    def _rule_wants_text_track(self, rule: object) -> bool:
        if self._is_structured_rule(rule):
            area = str(getattr(rule, "review_area", "") or "")
            return area in _STRUCTURED_TEXT_AREAS
        return getattr(rule, "rule_type", None) == RuleType.TEXT_AREA

    def _rule_wants_annotation_track(self, rule: object) -> bool:
        if self._is_structured_rule(rule):
            area = str(getattr(rule, "review_area", "") or "")
            return area == REVIEW_AREA_DRAWING
        return getattr(rule, "rule_type", None) == RuleType.KNOWN_ANNOTATION

    def _partition_rules_by_engine(self, rule_ids: List[str]) -> Tuple[List[str], List[str]]:
        """拆成模型审核（NL）/ 代码审核（structured）rule_id 列表。"""
        nl_ids: List[str] = []
        code_ids: List[str] = []
        for rid in rule_ids:
            rule = self.registry.get_rule(rid)
            if rule is None or not rule.enabled:
                continue
            if self._is_structured_rule(rule):
                code_ids.append(rid)
            else:
                nl_ids.append(rid)
        return nl_ids, code_ids

    def _rule_parse_needs(self, rule_ids: List[str]) -> Tuple[bool, bool]:
        need_text = False
        need_ann = False
        for rid in rule_ids:
            rule = self.registry.get_rule(rid)
            if rule is None or not rule.enabled:
                continue
            if self._rule_wants_text_track(rule):
                need_text = True
            if self._rule_wants_annotation_track(rule):
                need_ann = True
        if self.cfg.skip_text_parse:
            need_text = False
        if self.cfg.skip_dimension_parse or not getattr(self.cfg, "dimension_service_enabled", True):
            need_ann = False
        return need_text, need_ann

    def _split_rules_by_track(self, rule_ids: List[str]) -> Tuple[List[str], List[str]]:
        """按规则类型/审查区域拆成文本轨 / 标注轨 rule_id 列表。"""
        text_ids: List[str] = []
        ann_ids: List[str] = []
        for rid in rule_ids:
            rule = self.registry.get_rule(rid)
            if rule is None or not rule.enabled:
                continue
            if self._rule_wants_text_track(rule):
                text_ids.append(rid)
            if self._rule_wants_annotation_track(rule):
                ann_ids.append(rid)
        if self.cfg.skip_text_parse:
            text_ids = []
        if self.cfg.skip_dimension_parse or not getattr(self.cfg, "dimension_service_enabled", True):
            ann_ids = []
        return text_ids, ann_ids

    def _applicable_rule_ids(self, job: ReviewJob, rule_ids: List[str]) -> List[str]:
        """按任务图纸格式过滤规则（仅格式匹配的参与审核）。"""
        return filter_rule_ids_by_drawing_format(
            self.registry,
            rule_ids,
            job.media_type or "image",
        )

    def _run_rules_report(self, job: ReviewJob, rule_ids: List[str]) -> ReviewReport:
        """对给定 rule_ids 跑审核，返回本批报告（不写 job 终态）。

        NL → audit-model；structured → audit-engine；两路结果合并。
        """
        raw_count = len(rule_ids)
        rule_ids = self._applicable_rule_ids(job, rule_ids)
        if raw_count > len(rule_ids):
            job_logger_for(__name__, job, stage="audit").info(
                "图纸格式=%s：跳过 %d 条不适用规则，参与审核 %d 条",
                job_drawing_format(job.media_type or "image"),
                raw_count - len(rule_ids),
                len(rule_ids),
            )
        if not rule_ids:
            return ReviewReport(overall_status="PASS", results=[], summary={"total_rules": 0, "passed": 0, "failed": 0})
        if not self._ensure_drawing_loaded(job):
            raise ValueError("未找到解析结果，无法执行审核")

        nl_ids, code_ids = self._partition_rules_by_engine(rule_ids)
        merged = ReviewReport(overall_status="PASS", results=[], summary={"total_rules": 0, "passed": 0, "failed": 0})

        if nl_ids:
            if not self.cfg.llm_api_tokens:
                raise ValueError("模型审核需要 API Token，请设置 LLM_API_TOKEN 或 VLM_API_TOKENS")
            if self.cfg.audit_model_enabled:
                from drawing_review_service.audit.audit_model_client import call_audit_model_service

                nl_report = call_audit_model_service(
                    self.cfg,
                    job.drawing,  # type: ignore[arg-type]
                    nl_ids,
                    job_id=job.job_id,
                    job_label=job.display_name,
                )
            else:
                llm = LlmClient(
                    self.cfg.llm_api_base_url,
                    self.cfg.llm_model_name,
                    api_tokens=self.cfg.llm_api_tokens,
                    api_token_entries=self.cfg.llm_api_token_entries,
                    timeout_sec=self.cfg.llm_timeout_sec,
                    retry=self.cfg.llm_retry,
                    openai_compat=self.cfg.llm_openai_compat,
                    provider=self.cfg.llm_provider,
                )
                vlm = VlmClient(
                    self.cfg.vlm_api_base_url,
                    self.cfg.vlm_model_name,
                    api_tokens=self.cfg.vlm_api_tokens,
                    api_token_entries=self.cfg.vlm_api_token_entries,
                    timeout_sec=self.cfg.vlm_timeout_sec,
                    retry=self.cfg.vlm_retry,
                    openai_compat=self.cfg.vlm_openai_compat,
                    provider=self.cfg.vlm_provider,
                )
                dispatcher = AuditDispatcher(
                    self.registry,
                    llm,
                    vlm,
                    vision_audit_max_workers=self.cfg.vision_audit_max_workers,
                    example_merge_config=ExampleMergeConfig(
                        enabled=self.cfg.vision_merge_examples,
                        group_size=self.cfg.vision_merge_group_size,
                        min_count_to_merge=self.cfg.vision_merge_min_count,
                        max_total=self.cfg.vision_few_shot_max,
                    ),
                    few_shot_merge_cache_dir=self.cfg.few_shot_merge_cache_dir,
                )
                nl_report = dispatcher.run_rules(
                    job.drawing, nl_ids, job_id=job.job_id, job_label=job.display_name
                )  # type: ignore[arg-type]
            for r in nl_report.results:
                if not getattr(r, "audit_engine", None):
                    r.audit_engine = "model"
            merged = self._merge_reports(merged, nl_report.results)

        if code_ids:
            from drawing_review_service.audit.audit_engine_client import call_audit_engine_service

            code_report = call_audit_engine_service(
                self.cfg,
                job.drawing,  # type: ignore[arg-type]
                code_ids,
                job_id=job.job_id,
                job_label=job.display_name,
                page_1based=int(getattr(job, "page_1based", None) or 1),
            )
            for r in code_report.results:
                if not getattr(r, "audit_engine", None):
                    r.audit_engine = "code"
            merged = self._merge_reports(merged, code_report.results)

        return merged

    def _tracks_to_schedule(
        self,
        rule_ids: List[str],
        *,
        parse_tracks: Optional[List[str]] = None,
    ) -> List[str]:
        """需要调度的流水线轨。

        - parse_tracks=None：规则需要的轨 + 单轨时预跑另一轨（兼容旧行为）
        - parse_tracks 显式传入：只调度所列轨，不预跑另一轨（省 VLM/LLM）
        """
        need_text, need_ann = self._rule_parse_needs(rule_ids)
        if parse_tracks is not None:
            want = {str(t).strip().lower() for t in parse_tracks if str(t).strip()}
            # 规范化别名
            if "annotations" in want:
                want.discard("annotations")
                want.add("annotation")
            out: List[str] = []
            if "text" in want:
                out.append("text")
            if "annotation" in want:
                out.append("annotation")
            if not out:
                # 空列表视为「按规则需要、不预跑」
                if need_text:
                    out.append("text")
                if need_ann:
                    out.append("annotation")
            return out

        tracks: List[str] = []
        if need_text:
            tracks.append("text")
        if need_ann:
            tracks.append("annotation")
        # 与旧行为一致：规则只要一轨时，另一轨仍预跑解析（不审）
        if need_text and not need_ann:
            tracks.append("annotation")
        if need_ann and not need_text:
            tracks.append("text")
        seen = set()
        out2: List[str] = []
        for t in tracks:
            if t not in seen:
                seen.add(t)
                out2.append(t)
        return out2

    def _init_audit_status(self, job: ReviewJob, rule_ids: List[str]) -> None:
        applicable = self._applicable_rule_ids(job, rule_ids)
        text_ids, ann_ids = self._split_rules_by_track(applicable)
        job.audit_status = AuditTrackState(
            text="pending" if text_ids else "skipped",
            annotations="pending" if ann_ids else "skipped",
        )

    def _merge_reports(
        self,
        existing: Optional[ReviewReport],
        new_results: List[AuditResult],
    ) -> ReviewReport:
        by_id: dict[str, AuditResult] = {}
        if existing:
            for r in existing.results:
                by_id[r.rule_id] = r
        for r in new_results:
            by_id[r.rule_id] = r
        results = list(by_id.values())
        fail_count = sum(1 for r in results if r.audit_status == "FAIL")
        skip_count = sum(1 for r in results if r.audit_status == "SKIP")
        return ReviewReport(
            overall_status="FAIL" if fail_count else "PASS",
            results=results,
            summary={
                "total_rules": len(results),
                "passed": sum(1 for r in results if r.audit_status == "PASS"),
                "failed": fail_count,
                "skipped": skip_count,
            },
        )

    def _format_mismatch_skip_results(
        self, job: ReviewJob, rule_ids: List[str]
    ) -> List[AuditResult]:
        """图纸格式不匹配的规则：写入 SKIP 结论，避免「包里有 2 条却只显示 1 条」。"""
        from drawing_review_service.rules.drawing_format import rule_supports_drawing_format

        fmt = job_drawing_format(job.media_type or "image")
        out: List[AuditResult] = []
        for rid in rule_ids:
            rule = self.registry.get_rule(str(rid))
            if rule is None or not getattr(rule, "enabled", True):
                continue
            if rule_supports_drawing_format(rule, fmt):
                continue
            formats = [
                str(x).strip()
                for x in (getattr(rule, "drawing_formats", None) or ["PDF"])
                if str(x).strip()
            ] or ["PDF"]
            pkg_ids = list(getattr(rule, "package_ids", None) or [])
            if not pkg_ids and getattr(rule, "package_id", None):
                pkg_ids = [str(rule.package_id)]
            pkg_id = pkg_ids[0] if pkg_ids else ""
            pkg_name = ""
            if pkg_id and hasattr(self.registry, "get_package"):
                try:
                    pkg = self.registry.get_package(pkg_id)
                    pkg_name = str(getattr(pkg, "name", "") or "") if pkg else ""
                except Exception:
                    pkg_name = ""
            target = str(
                getattr(rule, "target_area_or_class", None)
                or getattr(rule, "review_area", None)
                or ""
            )
            out.append(
                AuditResult(
                    rule_id=str(rid),
                    rule_name=str(getattr(rule, "name", "") or rid),
                    rule_type=str(
                        getattr(getattr(rule, "rule_type", None), "value", None)
                        or getattr(rule, "rule_type", None)
                        or ""
                    ),
                    target=target,
                    severity=str(
                        getattr(getattr(rule, "severity", None), "value", None)
                        or getattr(rule, "severity", None)
                        or "ERROR"
                    ),
                    audit_status="SKIP",
                    audit_summary=(
                        f"当前图纸格式为 {fmt}，本规则仅适用于 "
                        f"{' / '.join(formats)}，已自动跳过（不计入 FAIL）。"
                    ),
                    package_id=pkg_id,
                    package_name=pkg_name,
                    audit_engine="gateway",
                    elapsed_sec=0.0,
                    batch_count=0,
                )
            )
        return out

    def _merge_and_save_report(self, job_id: str, new_results: List[AuditResult]) -> ReviewJob:
        """在锁内合并 findings，避免两轨并发写丢结果。"""
        with self._job_file_lock(job_id):
            job = self._load_job_unsafe(job_id)
            if job is None:
                raise KeyError(f"任务不存在: {job_id}")
            if job.pending_rule_ids:
                job.pending_report = self._merge_reports(job.pending_report, new_results)
            else:
                job.report = self._merge_reports(job.report, new_results)
            self._write_job_unsafe(job)
            return job

    def _set_audit_track_status(
        self,
        job_id: str,
        track: str,
        status: str,
        *,
        error: str = "",
    ) -> ReviewJob:
        """在锁内只更新单轨审核状态，避免两轨并发写 job.json 互相覆盖。"""
        with self._job_file_lock(job_id):
            job = self._load_job_unsafe(job_id)
            if job is None:
                raise KeyError(f"任务不存在: {job_id}")
            now = utc_now_iso()
            aus = job.audit_status
            if track == "text":
                if status == "running" and not aus.text_started_at:
                    aus.text_started_at = now
                elif status in ("done", "failed") and aus.text_started_at and aus.text_elapsed_sec <= 0:
                    aus.text_elapsed_sec = iso_elapsed_sec(aus.text_started_at)
                aus.text = status
                aus.text_error = error
            elif track == "annotation":
                if status == "running" and not aus.annotations_started_at:
                    aus.annotations_started_at = now
                elif status in ("done", "failed") and aus.annotations_started_at and aus.annotations_elapsed_sec <= 0:
                    aus.annotations_elapsed_sec = iso_elapsed_sec(aus.annotations_started_at)
                aus.annotations = status
                aus.annotations_error = error
            else:
                raise ValueError(f"未知 track: {track}")
            if status == "running" and job.status not in (JobStatus.DONE, JobStatus.FAILED):
                job.status = JobStatus.AUDITING
            self._write_job_unsafe(job)
            return job

    def _stamp_parse_track_timing(self, job_id: str, track: str, elapsed: float) -> None:
        """锁内只更新本轨解析耗时，避免与另一轨写盘互相覆盖。"""
        with self._job_file_lock(job_id):
            job = self._load_job_unsafe(job_id)
            if job is None:
                return
            cad = 0.0
            if job.drawing and job.drawing.parse_artifacts:
                cad = _cad_elapsed_from_artifacts(job.drawing.parse_artifacts)
            ps = job.parse_status
            sec = _as_sec(elapsed)
            if track == "text":
                if sec > 0:
                    ps.text_elapsed_sec = sec
                if cad > 0:
                    ps.text_cad_elapsed_sec = cad
            else:
                if sec > 0:
                    ps.annotations_elapsed_sec = sec
                if cad > 0:
                    ps.annotations_cad_elapsed_sec = cad
            self._write_job_unsafe(job)

    def _finalize_job_after_tracks(self, job: ReviewJob, rule_ids: List[str]) -> ReviewJob:
        """两轨（解析需求 + 审核需求）都终态后置 DONE/FAILED。"""
        job_id = job.job_id
        with self._job_file_lock(job_id):
            job = self._load_job_unsafe(job_id)
            if job is None:
                return job
            need_text, need_ann = self._rule_parse_needs(rule_ids)
            applicable = self._applicable_rule_ids(job, rule_ids)
            text_ids, ann_ids = self._split_rules_by_track(applicable)
            ps, aus = job.parse_status, job.audit_status

            parse_ready = (not need_text or self._track_settled(ps.text)) and (
                not need_ann or self._track_settled(ps.annotations)
            )
            audit_ready = aus.settled("text") and aus.settled("annotations")
            if not (parse_ready and audit_ready):
                if job.status not in (JobStatus.DONE, JobStatus.FAILED):
                    auditing = aus.text in ("running", "done") or aus.annotations in ("running", "done")
                    job.status = JobStatus.AUDITING if auditing else JobStatus.PARSING
                    self._write_job_unsafe(job)
                return job

            failed = False
            errs: List[str] = []
            if need_text and ps.text == "failed":
                failed = True
                errs.append(ps.text_error or "文本解析失败")
            if need_ann and ps.annotations == "failed":
                failed = True
                errs.append(ps.annotations_error or "标注解析失败")
            if text_ids and aus.text == "failed":
                failed = True
                errs.append(aus.text_error or "文本审核失败")
            if ann_ids and aus.annotations == "failed":
                failed = True
                errs.append(aus.annotations_error or "标注审核失败")

            if failed:
                job.status = JobStatus.FAILED
                job.error_message = "；".join(errs)
                self._discard_pending_rerun(job)
            else:
                job.status = JobStatus.DONE
                job.error_message = ""
                self._commit_pending_rerun(job)
                # 格式不适用规则补成 SKIP，报告条数与规则包一致、可解释
                skip_rs = self._format_mismatch_skip_results(
                    job, list(rule_ids or job.rule_ids or [])
                )
                if skip_rs:
                    job.report = self._merge_reports(job.report, skip_rs)
            self._write_job_unsafe(job)
            return job

    def schedule_track_pipelines(
        self,
        job: ReviewJob,
        rule_ids: List[str],
        *,
        parse_tracks: Optional[List[str]] = None,
    ) -> ReviewJob:
        """按轨调度：ARQ 时每轨独立入队（释放 Worker）；同步时线程池并行。

        parse_tracks 显式传入时只跑所列解析轨（不预跑另一轨）。
        """
        self._init_audit_status(job, rule_ids)
        tracks = self._tracks_to_schedule(rule_ids, parse_tracks=parse_tracks)
        # 未调度的解析轨标为 skipped，避免进度树一直「等待」
        if "text" not in tracks:
            job.parse_status.text = "skipped"
            job.parse_status.text_error = ""
        if "annotation" not in tracks:
            job.parse_status.annotations = "skipped"
            job.parse_status.annotations_error = ""
        if not tracks:
            job.status = JobStatus.DONE
            self._save_job(job)
            self._maybe_start_friendly_reminder(job.job_id)
            return job

        job.status = JobStatus.PARSING
        self._save_job(job)
        log = job_logger_for(__name__, job, stage="arq")
        log.info("分轨调度 pipelines=%s parse_tracks=%s", ",".join(tracks), parse_tracks)
        # 旁路：与解析/审核并行，不阻塞主轨
        self._maybe_start_friendly_reminder(job.job_id)

        if self._arq_enabled():
            from drawing_review_service.jobs.arq_client import enqueue_parse_and_audit_track

            for track in tracks:
                enqueue_parse_and_audit_track(self.cfg.redis_url, job.job_id, track, list(rule_ids))
            return job

        from concurrent.futures import ThreadPoolExecutor, as_completed

        with ThreadPoolExecutor(max_workers=min(2, len(tracks)), thread_name_prefix="job-track") as pool:
            futs = [pool.submit(self.run_track_pipeline, job.job_id, t, list(rule_ids)) for t in tracks]
            for fut in as_completed(futs):
                fut.result()
        return self.get_job(job.job_id) or job

    def _patch_friendly_reminder(self, job_id: str, state: FriendlyReminderState) -> None:
        """仅更新友情提醒字段，避免与解析/审核写盘互相覆盖。"""
        with self._job_file_lock(job_id):
            job = self._load_job_unsafe(job_id)
            if job is None:
                return
            job.friendly_reminder = state
            job.updated_at = utc_now_iso()
            self._write_job_unsafe(job)

    def _resolve_friendly_reminder_image(self, job: ReviewJob) -> str:
        """优先 upright/parse 位图；其次可读 PDF（由友情提醒侧统一转 PNG）。"""
        from drawing_review_service.parse.input_resolver import IMAGE_EXTENSIONS

        # DWG/PRT 源文件不能直接送 VLM；须等 CAD/解析产出位图
        accept = set(IMAGE_EXTENSIONS) | {".pdf"}
        candidates: List[str] = []
        try:
            candidates.append(self._parse_image_path_for_job(job))
        except Exception:
            pass
        if job.drawing and job.drawing.image_path:
            candidates.append(str(job.drawing.image_path))
        if job.image_path:
            candidates.append(str(job.image_path))
        if job.source_path:
            candidates.append(str(job.source_path))
        # 位图优先于 PDF
        bitmaps: List[str] = []
        pdfs: List[str] = []
        for raw in candidates:
            p = Path(raw)
            if not p.is_file():
                continue
            suf = p.suffix.lower()
            if suf not in accept:
                continue
            path = str(p.resolve())
            if suf == ".pdf":
                pdfs.append(path)
            else:
                bitmaps.append(path)
        return (bitmaps or pdfs or [""])[0]

    def _maybe_start_friendly_reminder(self, job_id: str) -> None:
        """配置开启时启动整图 VLM 旁路线程；关闭则标 skipped。"""
        job = self.get_job(job_id)
        if job is None:
            return
        if not bool(getattr(self.cfg, "friendly_reminder_enabled", False)):
            if job.friendly_reminder.status not in ("done", "failed", "running", "pending"):
                self._patch_friendly_reminder(job_id, FriendlyReminderState(status="skipped"))
            return
        cur = job.friendly_reminder.status
        if cur in ("pending", "running", "done"):
            return

        self._patch_friendly_reminder(job_id, FriendlyReminderState(status="pending"))

        def _worker() -> None:
            t0 = time.monotonic()
            log = job_logger(
                __name__,
                job_id=job_id,
                stage="friendly_reminder",
            )
            try:
                self._patch_friendly_reminder(
                    job_id, FriendlyReminderState(status="running")
                )
                image_path = ""
                deadline = time.monotonic() + 300.0
                while time.monotonic() < deadline:
                    j = self.get_job(job_id)
                    if j is None:
                        return
                    image_path = self._resolve_friendly_reminder_image(j)
                    if image_path:
                        break
                    time.sleep(2.0)
                if not image_path:
                    raise FileNotFoundError("等待超时：尚无可用于友情提醒的整图位图")

                fr_timeout = int(
                    getattr(self.cfg, "friendly_reminder_timeout_sec", 0)
                    or self.cfg.vlm_timeout_sec
                    or 600
                )
                fr_max_side = int(
                    getattr(self.cfg, "friendly_reminder_max_side", 0) or 1600
                )
                vlm = VlmClient(
                    self.cfg.vlm_api_base_url,
                    self.cfg.vlm_model_name,
                    api_tokens=self.cfg.vlm_api_tokens,
                    api_token_entries=self.cfg.vlm_api_token_entries,
                    timeout_sec=fr_timeout,
                    retry=self.cfg.vlm_retry,
                    openai_compat=self.cfg.vlm_openai_compat,
                    provider=self.cfg.vlm_provider,
                )
                from drawing_review_service.audit.friendly_reminder import (
                    friendly_reminder_error_message,
                    run_friendly_reminder_vlm,
                )

                items = run_friendly_reminder_vlm(
                    vlm, image_path, max_side=fr_max_side
                )
                elapsed = time.monotonic() - t0
                self._patch_friendly_reminder(
                    job_id,
                    FriendlyReminderState(
                        status="done",
                        items=items,
                        elapsed_sec=round(elapsed, 2),
                    ),
                )
                log.info("友情提醒完成 items=%d elapsed=%.1fs", len(items), elapsed)
            except Exception as e:
                from drawing_review_service.audit.friendly_reminder import (
                    friendly_reminder_error_message,
                )

                log.exception("友情提醒失败: %s", e)
                self._patch_friendly_reminder(
                    job_id,
                    FriendlyReminderState(
                        status="failed",
                        error=friendly_reminder_error_message(e)[:500],
                        elapsed_sec=round(time.monotonic() - t0, 2),
                    ),
                )

        threading.Thread(
            target=_worker, daemon=True, name=f"friendly-rem-{job_id[:8]}"
        ).start()

    def schedule_audit_tracks(self, job: ReviewJob, rule_ids: List[str]) -> ReviewJob:
        """解析已完成后：仅分轨审核入队（仍各自独立 Worker）。"""
        text_ids, ann_ids = self._split_rules_by_track(rule_ids)
        self._init_audit_status(job, rule_ids)
        tracks: List[str] = []
        if text_ids:
            tracks.append("text")
        if ann_ids:
            tracks.append("annotation")
        if not tracks:
            job.status = JobStatus.DONE
            self._commit_pending_rerun(job)
            self._save_job(job)
            return job
        job.status = JobStatus.AUDITING
        self._save_job(job)
        if self._arq_enabled():
            from drawing_review_service.jobs.arq_client import enqueue_audit_track

            for track in tracks:
                enqueue_audit_track(self.cfg.redis_url, job.job_id, track, list(rule_ids))
            return job
        from concurrent.futures import ThreadPoolExecutor, as_completed

        with ThreadPoolExecutor(max_workers=min(2, len(tracks)), thread_name_prefix="audit-track") as pool:
            futs = [
                pool.submit(self.run_track_pipeline, job.job_id, t, list(rule_ids), True)
                for t in tracks
            ]
            for fut in as_completed(futs):
                fut.result()
        return self.get_job(job.job_id) or job

    def run_track_pipeline(
        self,
        job_id: str,
        track: str,
        rule_ids: List[str],
        audit_only: bool = False,
    ) -> None:
        """单轨：解析（可选）→ 该轨规则审核 → 合并 report → 尝试终态。

        设计意图：ARQ 上每个 track 一个 job，文本轨审完即可释放 Worker，
        不必与标注轨共占同一 Worker 槽位。
        """
        if track not in ("text", "annotation"):
            raise ValueError(f"未知 track: {track}")

        job = self.get_job(job_id)
        if job is None:
            logger.error("run_track_pipeline 找不到任务 %s", job_id)
            return

        text_ids, ann_ids = self._split_rules_by_track(self._applicable_rule_ids(job, rule_ids))
        audit_ids = text_ids if track == "text" else ann_ids
        need_text, need_ann = self._rule_parse_needs(rule_ids)
        parse_needed = (track == "text" and need_text) or (track == "annotation" and need_ann)

        log = job_logger(
            __name__,
            job_id=job_id,
            job_label=job.display_name,
            stage="parse" if not audit_only else "audit",
            track=track,
        )

        try:
            if not audit_only:
                self._parse_single_track(job_id, track, log)
            else:
                # 仅审核：等到本轨解析终态（规则需要或本轨有审核）
                self._wait_one_parse_track(
                    job_id, track, needed=bool(audit_ids) or parse_needed
                )

            job = self.get_job(job_id)
            if job is None:
                return

            if not audit_ids:
                job = self._set_audit_track_status(job_id, track, "skipped")
                self._finalize_job_after_tracks(job, rule_ids)
                log.info("本轨无审核规则（预跑或跳过），结束")
                return

            # 解析失败则本轨审核失败
            ps = job.parse_status
            parse_st = ps.text if track == "text" else ps.annotations
            if parse_st == "failed":
                err = ps.text_error if track == "text" else ps.annotations_error
                job = self._set_audit_track_status(
                    job_id,
                    track,
                    "failed",
                    error=err or "解析失败，跳过本轨审核",
                )
                self._finalize_job_after_tracks(job, rule_ids)
                log.error("解析失败，本轨审核跳过")
                return

            job = self._set_audit_track_status(job_id, track, "running")
            log.info("开始本轨审核 rules=%d", len(audit_ids))

            partial = self._run_rules_report(job, audit_ids)
            self._merge_and_save_report(job_id, partial.results)
            job = self._set_audit_track_status(job_id, track, "done")
            log.info("本轨审核完成，已合并 findings，overall=%s", job.report.overall_status if job.report else "-")
            self._finalize_job_after_tracks(job, rule_ids)
        except Exception as e:
            log.exception("轨流水线失败 track=%s: %s", track, e)
            job = self.get_job(job_id)
            if job is None:
                return
            if audit_ids:
                job = self._set_audit_track_status(job_id, track, "failed", error=str(e))
            self._finalize_job_after_tracks(job, rule_ids)

    def _wait_one_parse_track(
        self,
        job_id: str,
        track: str,
        *,
        needed: bool,
        timeout_sec: float = 7200,
        poll_interval: float = 1.0,
    ) -> None:
        if not needed:
            return
        deadline = time.monotonic() + timeout_sec
        while time.monotonic() < deadline:
            job = self.get_job(job_id)
            if job is None:
                return
            st = job.parse_status.text if track == "text" else job.parse_status.annotations
            if self._track_settled(st):
                return
            time.sleep(poll_interval)

    def _parse_single_track(self, job_id: str, track: str, log: logging.Logger) -> None:
        """只跑一轨解析，并合并写入 unified_drawing（带 job 锁语义：经 _save_job）。"""
        job = self.get_job(job_id)
        if job is None:
            return
        page = self._page_from_job(job)
        parse_dir = Path(job.work_dir) / "parse"
        parse_dir.mkdir(parents=True, exist_ok=True)
        parse_image_path = self._parse_image_path_for_job(job, page)

        ps = job.parse_status
        cur = ps.text if track == "text" else ps.annotations
        if cur == "done":
            log.info("本轨解析已完成，跳过")
            return
        if cur == "failed":
            log.warning("本轨解析已失败，跳过重试")
            return

        started = utc_now_iso()
        t0 = time.perf_counter()
        if track == "text":
            job.parse_status.text = "running"
            if not job.parse_status.text_started_at:
                job.parse_status.text_started_at = started
        else:
            job.parse_status.annotations = "running"
            if not job.parse_status.annotations_started_at:
                job.parse_status.annotations_started_at = started
        if job.status not in (JobStatus.DONE, JobStatus.FAILED):
            job.status = JobStatus.PARSING
        self._save_job(job)

        try:
            if track == "text":
                if job.media_type == "dwg":
                    if not self.cfg.text_extract_enabled:
                        job = self._get_job_with_retry(job_id) or job
                        disk = self._load_drawing_from_disk(job)
                        if disk is not None:
                            job.drawing = disk
                        drawing = self._ensure_drawing_shell(job, parse_image_path)
                        job.drawing = drawing
                        job.parse_status.text = "failed"
                        job.parse_status.text_error = "DWG 文本轨需要 text_extract_service.enabled=true"
                        self._persist_drawing(job)
                        self._save_job(job)
                        return
                    log.info("提取 DWG 文本四块")
                    from drawing_review_service.parse.dwg_text import parse_dwg_text

                    page = self._page_from_job(job)
                    text_areas, art, parse_img = parse_dwg_text(
                        dwg_path=job.source_path or page.source_path or parse_image_path,
                        work_dir=parse_dir,
                        review_cfg=self.cfg,
                        page_1based=job.page_1based,
                        job_id=job.job_id,
                        job_label=job.display_name,
                    )
                    job = self._get_job_with_retry(job_id) or job
                    disk = self._load_drawing_from_disk(job)
                    if disk is not None:
                        job.drawing = disk
                    drawing = self._ensure_drawing_shell(job, parse_img or parse_image_path)
                    drawing.text_areas = text_areas
                    drawing.parse_artifacts.update(art)
                    if parse_img:
                        drawing.image_path = parse_img
                        job.image_path = parse_img
                    job.drawing = drawing
                    st, err = assess_text_parse_outcome(text_areas, drawing.parse_artifacts)
                    job.parse_status.text = st
                    job.parse_status.text_error = err
                    self._persist_drawing(job)
                    self._save_job(job)
                    log.info("本轨解析完成")
                    return
                if job.media_type == "prt":
                    if not self.cfg.text_extract_enabled:
                        job = self._get_job_with_retry(job_id) or job
                        disk = self._load_drawing_from_disk(job)
                        if disk is not None:
                            job.drawing = disk
                        drawing = self._ensure_drawing_shell(job, parse_image_path)
                        job.drawing = drawing
                        job.parse_status.text = "failed"
                        job.parse_status.text_error = "PRT 文本轨需要 text_extract_service.enabled=true"
                        self._persist_drawing(job)
                        self._save_job(job)
                        return
                    log.info("提取 PRT 文本四块")
                    from drawing_review_service.parse.prt_text import parse_prt_text

                    page = self._page_from_job(job)
                    text_areas, art, parse_img = parse_prt_text(
                        prt_path=job.source_path or page.source_path or parse_image_path,
                        work_dir=parse_dir,
                        review_cfg=self.cfg,
                        prt_model_path=job.prt_model_path or "",
                        prt_model_paths=job.prt_model_paths or None,
                        page_1based=job.page_1based,
                        job_id=job.job_id,
                        job_label=job.display_name,
                    )
                    job = self._get_job_with_retry(job_id) or job
                    disk = self._load_drawing_from_disk(job)
                    if disk is not None:
                        job.drawing = disk
                    drawing = self._ensure_drawing_shell(job, parse_img or parse_image_path)
                    drawing.text_areas = text_areas
                    drawing.parse_artifacts.update(art)
                    if parse_img:
                        drawing.image_path = parse_img
                        job.image_path = parse_img
                    job.drawing = drawing
                    st, err = assess_text_parse_outcome(text_areas, drawing.parse_artifacts)
                    job.parse_status.text = st
                    job.parse_status.text_error = err
                    self._persist_drawing(job)
                    self._save_job(job)
                    log.info("本轨解析完成")
                    return
                log.info("提取文本四块")
                text_areas, art = parse_text_only(
                    parse_image_path,
                    parse_dir,
                    llm_api_base=self.cfg.llm_api_base_url,
                    llm_model=self.cfg.llm_model_name,
                    llm_token=self.cfg.pick_llm_token(),
                    review_cfg=self.cfg,
                    job_id=job.job_id,
                    job_label=job.display_name,
                )
                job = self._get_job_with_retry(job_id) or job
                disk = self._load_drawing_from_disk(job)
                if disk is not None:
                    job.drawing = disk
                drawing = self._ensure_drawing_shell(job, parse_image_path)
                drawing.text_areas = text_areas
                drawing.parse_artifacts.update(art)
                job.drawing = drawing
                st, err = assess_text_parse_outcome(text_areas, drawing.parse_artifacts)
                job.parse_status.text = st
                job.parse_status.text_error = err
            else:
                if self.dimension_client is None:
                    raise RuntimeError("dimension 服务未启用，无法解析标注")
                log.info("提取标注信息（dimension）")
                annotations, art = parse_annotations_only(
                    parse_image_path,
                    parse_dir,
                    dimension_client=self.dimension_client,
                    job_id=job.job_id,
                    job_label=job.display_name,
                    media_type=job.media_type,
                    source_path=job.source_path or page.source_path,
                    prt_model_path=job.prt_model_path or "",
                    prt_model_paths=job.prt_model_paths or None,
                    page_1based=job.page_1based,
                    review_cfg=self.cfg,
                )
                job = self._get_job_with_retry(job_id) or job
                disk = self._load_drawing_from_disk(job)
                if disk is not None:
                    job.drawing = disk
                drawing = self._ensure_drawing_shell(job, art.get("parse_image_path") or parse_image_path)
                drawing.annotations = annotations
                drawing.parse_artifacts.update(art)
                if art.get("parse_image_path"):
                    drawing.image_path = str(art["parse_image_path"])
                    job.image_path = drawing.image_path
                job.drawing = drawing
                job.parse_status.annotations = "done"
                job.parse_status.annotations_error = ""
            self._persist_drawing(job)
            self._save_job(job)
            log.info("本轨解析完成")
        except Exception as e:
            log.exception("本轨解析失败: %s", e)
            job = self.get_job(job_id) or job
            if track == "text":
                job.parse_status.text = "failed"
                job.parse_status.text_error = str(e)
            else:
                job.parse_status.annotations = "failed"
                job.parse_status.annotations_error = str(e)
            self._save_job(job)
            raise
        finally:
            self._stamp_parse_track_timing(job_id, track, time.perf_counter() - t0)

    def _audit_job(self, job: ReviewJob, rule_ids: List[str]) -> ReviewJob:
        """兼容入口：同步分轨审核（或一次跑完全部规则后合并）。"""
        return self.schedule_audit_tracks(job, rule_ids)

    def _parse_image_path_for_job(self, job: ReviewJob, page: Optional[ResolvedPage] = None) -> str:
        """解析/审核使用的图像路径：优先已校正 upright 图。"""
        cached = parse_image_path_from_job_work_dir(job.work_dir)
        if cached:
            return cached
        if job.drawing and job.drawing.parse_artifacts:
            art = job.drawing.parse_artifacts
            for key in ("parse_image_path", "upright_image_path", "image_path"):
                p = art.get(key)
                if p and Path(p).is_file():
                    return str(Path(p).resolve())
        if page is not None:
            return page.raster_path
        return job.image_path

    def _ensure_page_orientation(
        self,
        job: ReviewJob,
        page: ResolvedPage,
        parse_dir: Path,
    ) -> str:
        """解析前校正方向，写入 parse/orientation 并合并到 drawing artifacts。"""
        log = job_logger_for(__name__, job, stage="parse", track="orientation")
        result = normalize_page_orientation(
            page.raster_path,
            parse_dir,
            review_cfg=self.cfg,
            job_id=job.job_id,
            job_label=job.display_name,
        )
        parse_image = result.parse_image_path
        if job.drawing is None:
            job.drawing = UnifiedDrawingModel(
                drawing_id=uuid4().hex[:12],
                image_path=parse_image,
                text_areas=TextAreaData(),
                annotations=[],
                parse_artifacts={"image_path": parse_image, **result.artifacts},
            )
        else:
            job.drawing.image_path = parse_image
            job.drawing.parse_artifacts.setdefault("source_image_path", result.source_image_path)
            job.drawing.parse_artifacts["image_path"] = parse_image
            job.drawing.parse_artifacts.update(result.artifacts)
        log.info("解析将使用图像 path=%s", parse_image)
        return parse_image

    def _ensure_drawing_shell(self, job: ReviewJob, raster_path: str) -> UnifiedDrawingModel:
        if job.drawing is None:
            job.drawing = UnifiedDrawingModel(
                drawing_id=uuid4().hex[:12],
                image_path=raster_path,
                text_areas=TextAreaData(),
                annotations=[],
                parse_artifacts={"image_path": raster_path},
            )
        return job.drawing

    def _persist_drawing(self, job: ReviewJob) -> None:
        if job.drawing is None:
            return
        parse_dir = Path(job.work_dir) / "parse"
        parse_dir.mkdir(parents=True, exist_ok=True)
        path = parse_dir / "unified_drawing.json"
        path.write_text(json.dumps(job.drawing.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        job.drawing.parse_artifacts["unified_model"] = str(path)

    def _start_background_text(self, job_id: str, raster_path: str) -> None:
        def _worker() -> None:
            job = self.get_job(job_id)
            log = job_logger_for(__name__, job, stage="parse", track="text") if job else job_logger(
                __name__, job_id=job_id, stage="parse", track="text"
            )
            if job is None:
                return
            try:
                job.parse_status.text = "running"
                self._save_job(job)
                log.info("后台继续提取文本四块（版面+OCR+VLM）")
                text_areas, art = parse_text_only(
                    raster_path,
                    Path(job.work_dir) / "parse",
                    llm_api_base=self.cfg.llm_api_base_url,
                    llm_model=self.cfg.llm_model_name,
                    llm_token=self.cfg.pick_llm_token(),
                    review_cfg=self.cfg,
                    job_id=job.job_id,
                    job_label=job.display_name,
                )
                job = self._get_job_with_retry(job_id)
                if job is None:
                    log.error("解析完成后无法读取 job.json")
                    return
                drawing = self._ensure_drawing_shell(job, raster_path)
                drawing.text_areas = text_areas
                drawing.parse_artifacts.update(art)
                st, err = assess_text_parse_outcome(text_areas, drawing.parse_artifacts)
                job.parse_status.text = st
                job.parse_status.text_error = err
                self._persist_drawing(job)
                self._save_job(job)
                log.info("后台文本四块提取完成 status=%s", st)
            except Exception as e:
                log.exception("后台文本四块提取失败: %s", e)
                job = self.get_job(job_id)
                if job:
                    job.parse_status.text = "failed"
                    job.parse_status.text_error = str(e)
                    self._save_job(job)

        threading.Thread(target=_worker, daemon=True, name=f"parse-text-{job_id[:8]}").start()

    def _start_background_annotations(self, job_id: str, raster_path: str) -> None:
        def _worker() -> None:
            job = self.get_job(job_id)
            log = job_logger_for(__name__, job, stage="parse", track="annotation") if job else job_logger(
                __name__, job_id=job_id, stage="parse", track="annotation"
            )
            if job is None:
                return
            try:
                job.parse_status.annotations = "running"
                self._save_job(job)
                log.info("后台继续提取标注信息（dimension 服务）")
                annotations, art = parse_annotations_only(
                    raster_path,
                    Path(job.work_dir) / "parse",
                    dimension_client=self.dimension_client,
                    job_id=job.job_id,
                    job_label=job.display_name,
                    media_type=job.media_type,
                    source_path=job.source_path or raster_path,
                    prt_model_path=job.prt_model_path or "",
                    prt_model_paths=job.prt_model_paths or None,
                    page_1based=job.page_1based,
                    review_cfg=self.cfg,
                )
                job = self._get_job_with_retry(job_id)
                if job is None:
                    log.error("解析完成后无法读取 job.json")
                    return
                drawing = self._ensure_drawing_shell(job, art.get("parse_image_path") or raster_path)
                drawing.annotations = annotations
                drawing.parse_artifacts.update(art)
                if art.get("parse_image_path"):
                    drawing.image_path = str(art["parse_image_path"])
                    job.image_path = drawing.image_path
                job.parse_status.annotations = "done"
                job.parse_status.annotations_error = ""
                self._persist_drawing(job)
                self._save_job(job)
                log.info("后台标注提取完成，共 %d 条", len(annotations))
            except Exception as e:
                log.exception("后台标注提取失败: %s", e)
                job = self.get_job(job_id)
                if job:
                    job.parse_status.annotations = "failed"
                    job.parse_status.annotations_error = str(e)
                    self._save_job(job)

        threading.Thread(target=_worker, daemon=True, name=f"parse-ann-{job_id[:8]}").start()

    def _arq_enabled(self) -> bool:
        """queue.enabled=true 且配置了 redis_url 时走 ARQ。"""
        return bool(self.cfg.queue_enabled and self.cfg.redis_url)

    def _page_from_job(self, job: ReviewJob) -> ResolvedPage:
        return ResolvedPage(
            raster_path=job.image_path,
            source_path=job.source_path or job.image_path,
            page_index_0=max(0, job.page_1based - 1),
            total_pages=job.total_pages,
            is_pdf=job.media_type == "pdf",
            media_type=job.media_type or "image",
        )

    def _init_job_for_page(
        self,
        page: ResolvedPage,
        rule_ids: List[str],
        *,
        source_filename: str,
        batch_id: str = "",
        task_name: str = "",
        package_ids: Optional[List[str]] = None,
        prt_model_path: str = "",
        prt_model_paths: Optional[List[str]] = None,
        prt_group_id: str = "",
        origin: str = "ui",
        created_by: Optional[JobCreator] = None,
    ) -> ReviewJob:
        """创建 job 目录与 job.json，尚未开始解析。"""
        need_text, need_ann = self._rule_parse_needs(rule_ids)
        job = ReviewJob.new(
            page.raster_path,
            rule_ids,
            source_path=page.source_path,
            source_filename=source_filename,
            media_type=page.media_type or ("pdf" if page.is_pdf else "image"),
            page_1based=page.page_1based,
            total_pages=page.total_pages,
            batch_id=batch_id,
            prt_model_path=prt_model_path,
            prt_model_paths=prt_model_paths,
            prt_group_id=prt_group_id,
            task_name=task_name,
            package_ids=package_ids,
            origin=origin,
        )
        apply_creator_to_job(job, created_by, origin=origin)
        job.work_dir = str(self._job_dir(job.job_id))
        Path(job.work_dir).mkdir(parents=True, exist_ok=True)
        if need_text or need_ann:
            job.parse_status = ParseTrackState(text="pending", annotations="pending")
        else:
            job.parse_status = ParseTrackState(text="skipped", annotations="skipped")
        job.status = JobStatus.PENDING
        self._save_job(job)
        job_logger_for(__name__, job, stage="parse").info(
            "已创建任务目录 data/jobs/%s/（完整 id 见 job.json）",
            job.job_id,
        )
        return job

    def run_parse_phase(self, job: ReviewJob, rule_ids: List[str]) -> ReviewJob:
        """执行解析（可被 API 线程或 ARQ Worker 调用）。"""
        page = self._page_from_job(job)
        need_text, need_ann = self._rule_parse_needs(rule_ids)
        log = job_logger_for(__name__, job, stage="parse")
        need_parts: List[str] = []
        if need_text:
            need_parts.append("文本四块")
        if need_ann:
            need_parts.append("标注信息")
        need_desc = "、".join(need_parts) if need_parts else "（规则未要求解析）"

        try:
            job.status = JobStatus.PARSING
            self._save_job(job)
            log.info("开始解析图纸，规则需要：%s", need_desc)

            parse_dir = Path(job.work_dir) / "parse"
            parse_dir.mkdir(parents=True, exist_ok=True)
            if job.media_type in ("dwg", "prt"):
                parse_image_path = str(Path(job.source_path or job.image_path).resolve())
            else:
                parse_image_path = self._ensure_page_orientation(job, page, parse_dir)
            orient_artifacts = (
                extract_orientation_artifacts(job.drawing.parse_artifacts)
                if job.drawing and job.drawing.parse_artifacts
                else {}
            )
            # 审核闸门只等「规则需要的轨」：need=false 的轨不阻塞审核。
            # 另一轨「后台预跑」：仍提取以填充缓存，便于换规则复审；失败不卡住当次审核。
            sync_text = need_text
            sync_ann = need_ann
            async_text = False
            async_ann = False

            if need_text and not need_ann:
                sync_text, sync_ann = True, False
                async_ann = True  # 后台预跑标注（不参与审核闸门）
            elif need_ann and not need_text:
                sync_text, sync_ann = False, True
                async_text = True  # 后台预跑文本（不参与审核闸门）
            elif need_text and need_ann:
                # 两轨都需要：parse_drawing 内 ThreadPool 并行；审核等两轨都终态
                sync_text, sync_ann = True, True

            if sync_text or sync_ann:
                drawing = parse_drawing(
                    parse_image_path,
                    parse_dir,
                    dimension_client=self.dimension_client,
                    llm_api_base=self.cfg.llm_api_base_url,
                    llm_model=self.cfg.llm_model_name,
                    llm_token=self.cfg.pick_llm_token(),
                    skip_text=not sync_text,
                    skip_annotations=not sync_ann,
                    job_id=job.job_id,
                    job_label=job.display_name,
                    review_cfg=self.cfg,
                    media_type=job.media_type,
                    source_path=job.source_path or page.source_path,
                    prt_model_path=job.prt_model_path or "",
                    prt_model_paths=job.prt_model_paths or None,
                    page_1based=job.page_1based,
                )
                job.drawing = drawing
                if drawing.image_path:
                    job.image_path = drawing.image_path
                job.drawing.parse_artifacts.update(orient_artifacts)
                job.drawing.parse_artifacts.setdefault("source_image_path", page.raster_path)
                if sync_text:
                    st, err = assess_text_parse_outcome(drawing.text_areas, drawing.parse_artifacts)
                    job.parse_status.text = st
                    job.parse_status.text_error = err
                if sync_ann:
                    job.parse_status.annotations = "done"
                self._persist_drawing(job)
            else:
                job.drawing = self._ensure_drawing_shell(job, parse_image_path)
                job.drawing.parse_artifacts.update(orient_artifacts)
                job.drawing.parse_artifacts.setdefault("source_image_path", page.raster_path)

            if async_text:
                job.parse_status.text = "running"
            elif not need_text:
                job.parse_status.text = "skipped"

            if async_ann:
                job.parse_status.annotations = "running"
            elif not need_ann:
                job.parse_status.annotations = "skipped"

            self._save_job(job)

            if async_text:
                log.info("文本四块将在后台继续（当前先完成标注提取）")
                self._start_background_text(job.job_id, parse_image_path)
            if async_ann:
                log.info("标注提取将在后台继续")
                self._start_background_annotations(job.job_id, parse_image_path)

            job.status = JobStatus.PARSED
            self._save_job(job)
            log.info("本页解析主流程结束，可进入审核")
            return job
        except Exception as e:
            log.exception("解析失败: %s", e)
            job.status = JobStatus.FAILED
            job.error_message = str(e)
            self._save_job(job)
            return job

    def _parse_single_page(
        self,
        page: ResolvedPage,
        rule_ids: List[str],
        *,
        source_filename: str,
        batch_id: str = "",
        task_name: str = "",
        package_ids: Optional[List[str]] = None,
        prt_model_path: str = "",
        prt_model_paths: Optional[List[str]] = None,
        prt_group_id: str = "",
        created_by: Optional[JobCreator] = None,
    ) -> ReviewJob:
        job = self._init_job_for_page(
            page,
            rule_ids,
            source_filename=source_filename,
            batch_id=batch_id,
            task_name=task_name,
            package_ids=package_ids,
            prt_model_path=prt_model_path,
            prt_model_paths=prt_model_paths,
            prt_group_id=prt_group_id,
            created_by=created_by,
        )
        return self.run_parse_phase(job, rule_ids)

    def create_and_run(
        self,
        source_path: str,
        rule_ids: List[str],
        *,
        pages_spec: Optional[str] = None,
        source_filename: str = "",
        task_name: str = "",
        batch_id: Optional[str] = None,
        parse_tracks: Optional[List[str]] = None,
        origin: str = "ui",
        created_by: Optional[JobCreator] = None,
    ) -> List[ReviewJob]:
        ensure_license()
        source_path = str(Path(source_path).expanduser().resolve())
        info = inspect_media(source_path)
        filename = source_filename or info["filename"]
        if batch_id is None:
            batch_id = uuid4().hex[:12] if info["media_type"] == "pdf" and info["page_count"] > 1 else ""

        staging_work = self.staging_dir / "resolve" / uuid4().hex
        pages = resolve_pages(source_path, staging_work, pages_spec=pages_spec)
        jobs: List[ReviewJob] = []
        for page in pages:
            job = self._init_job_for_page(
                page,
                rule_ids,
                source_filename=filename,
                batch_id=batch_id,
                task_name=task_name,
                origin=origin or "ui",
                created_by=created_by,
            )
            # 分轨调度：ARQ 下 text / annotation 各占独立 Worker，审完即释放
            job = self.schedule_track_pipelines(job, rule_ids, parse_tracks=parse_tracks)
            job_logger_for(__name__, job, stage="arq").info(
                "已分轨调度（queue=%s）tracks=%s",
                self._arq_enabled(),
                ",".join(self._tracks_to_schedule(rule_ids, parse_tracks=parse_tracks)) or "-",
            )
            jobs.append(job)
        return jobs

    def create_and_run_from_staged(
        self,
        upload_id: str,
        rule_ids: List[str],
        *,
        pages_spec: Optional[str] = None,
        task_name: str = "",
        created_by: Optional[JobCreator] = None,
    ) -> List[ReviewJob]:
        meta = self.get_batch_staged_meta(upload_id)
        if meta.get("file_count", 1) <= 1 and len(meta.get("files") or []) == 1:
            f0 = meta["files"][0]
            return self.create_and_run(
                f0["staged_path"],
                rule_ids,
                pages_spec=pages_spec,
                source_filename=f0.get("filename") or Path(f0["staged_path"]).name,
                task_name=task_name,
                created_by=created_by,
            )
        return self.create_and_run_from_batch_staged(
            upload_id, rule_ids, pages_spec=pages_spec, task_name=task_name, created_by=created_by
        )

    def create_and_run_from_batch_staged(
        self,
        batch_upload_id: str,
        rule_ids: List[str],
        *,
        pages_spec: Optional[str] = None,
        task_name: str = "",
        shared_batch_id: str = "",
        created_by: Optional[JobCreator] = None,
    ) -> List[ReviewJob]:
        meta = self.get_batch_staged_meta(batch_upload_id)
        files = meta.get("files") or []
        if not files:
            raise FileNotFoundError(f"批量暂存无有效文件: {batch_upload_id}")

        bid = shared_batch_id or uuid4().hex[:12]
        all_jobs: List[ReviewJob] = []

        for entry in files:
            jobs = self.create_and_run(
                entry["staged_path"],
                rule_ids,
                pages_spec=pages_spec if entry.get("media_type") == "pdf" else "1",
                source_filename=entry.get("filename") or Path(entry["staged_path"]).name,
                task_name=task_name,
                batch_id=bid,
                created_by=created_by,
            )
            all_jobs.extend(jobs)
        return all_jobs

    def create_and_run_batch_file(
        self,
        batch_upload_id: str,
        file_index: int,
        rule_ids: List[str],
        *,
        pages_spec: Optional[str] = None,
        task_name: str = "",
        shared_batch_id: str = "",
        package_ids: Optional[List[str]] = None,
        created_by: Optional[JobCreator] = None,
    ) -> List[ReviewJob]:
        """从批量暂存按文件索引创建任务并分轨入队（解析+审核），立即返回。

        供前端并行提交多文件；实际工作由 ARQ Worker 并行消费，不再在 API 内同步跑解析。
        """
        ensure_license()
        meta = self.get_batch_staged_meta(batch_upload_id)
        files = meta.get("files") or []
        if not files:
            raise FileNotFoundError(f"批量暂存无有效文件: {batch_upload_id}")
        if file_index < 0 or file_index >= len(files):
            raise ValueError(f"file_index 越界: {file_index}")

        entry = files[file_index]
        bid = shared_batch_id or uuid4().hex[:12]
        source_path = str(Path(entry["staged_path"]).expanduser().resolve())
        staging_work = self.staging_dir / "resolve" / uuid4().hex
        pages = resolve_pages(
            source_path,
            staging_work,
            pages_spec=pages_spec if entry.get("media_type") == "pdf" else "1",
        )
        filename = entry.get("filename") or Path(entry["staged_path"]).name
        job_logger(
            __name__,
            job_label=filename,
            stage="arq",
        ).info("批量任务入队（解析+审核）[%d/%d] %s", file_index + 1, len(files), filename)
        jobs: List[ReviewJob] = []
        for page in pages:
            job = self._init_job_for_page(
                page,
                rule_ids,
                source_filename=filename,
                batch_id=bid,
                task_name=task_name,
                package_ids=package_ids,
                created_by=created_by,
            )
            jobs.append(self.schedule_track_pipelines(job, rule_ids))
        return jobs

    def create_and_run_batch_group(
        self,
        batch_upload_id: str,
        group: dict,
        rule_ids: List[str],
        *,
        task_name: str = "",
        shared_batch_id: str = "",
        package_ids: Optional[List[str]] = None,
        created_by: Optional[JobCreator] = None,
    ) -> List[ReviewJob]:
        """PRT 分组：创建任务并分轨入队（解析+审核），立即返回。"""
        ensure_license()
        meta = self.get_batch_staged_meta(batch_upload_id)
        files = meta.get("files") or []
        if not files:
            raise FileNotFoundError(f"批量暂存无有效文件: {batch_upload_id}")

        drawing_path, model_paths = resolve_group_paths(files, group)
        bid = shared_batch_id or uuid4().hex[:12]
        staging_work = self.staging_dir / "resolve" / uuid4().hex
        pages = resolve_pages(drawing_path, staging_work, pages_spec="1")
        filename = str(
            group.get("drawing_filename") or group.get("model_filename") or Path(drawing_path).name
        )
        group_id = str(group.get("group_id") or "")
        primary_model = model_paths[0] if model_paths else ""
        job_logger(
            __name__,
            job_label=filename,
            stage="arq",
        ).info(
            "PRT 分组入队（解析+审核）drawing=%s models=%s",
            filename,
            [Path(p).name for p in model_paths] if model_paths else "-",
        )
        jobs: List[ReviewJob] = []
        for page in pages:
            job = self._init_job_for_page(
                page,
                rule_ids,
                source_filename=filename,
                batch_id=bid,
                task_name=task_name,
                package_ids=package_ids,
                prt_model_path=primary_model,
                prt_model_paths=model_paths,
                prt_group_id=group_id,
                created_by=created_by,
            )
            jobs.append(self.schedule_track_pipelines(job, rule_ids))
        return jobs

    def create_and_parse_batch_file(
        self,
        batch_upload_id: str,
        file_index: int,
        rule_ids: List[str],
        *,
        pages_spec: Optional[str] = None,
        task_name: str = "",
        shared_batch_id: str = "",
        package_ids: Optional[List[str]] = None,
        created_by: Optional[JobCreator] = None,
    ) -> List[ReviewJob]:
        """从批量暂存中按文件索引仅执行解析（不审核）。"""
        ensure_license()
        meta = self.get_batch_staged_meta(batch_upload_id)
        files = meta.get("files") or []
        if not files:
            raise FileNotFoundError(f"批量暂存无有效文件: {batch_upload_id}")
        if file_index < 0 or file_index >= len(files):
            raise ValueError(f"file_index 越界: {file_index}")

        entry = files[file_index]
        bid = shared_batch_id or uuid4().hex[:12]
        source_path = str(Path(entry["staged_path"]).expanduser().resolve())
        staging_work = self.staging_dir / "resolve" / uuid4().hex
        pages = resolve_pages(
            source_path,
            staging_work,
            pages_spec=pages_spec if entry.get("media_type") == "pdf" else "1",
        )
        filename = entry.get("filename") or Path(entry["staged_path"]).name
        job_logger(
            __name__,
            job_label=filename,
            stage="parse",
        ).info("批量任务开始解析文件 [%d/%d] %s", file_index + 1, len(files), filename)
        jobs: List[ReviewJob] = []
        for page in pages:
            jobs.append(
                self._parse_single_page(
                    page,
                    rule_ids,
                    source_filename=filename,
                    batch_id=bid,
                    task_name=task_name,
                    package_ids=package_ids,
                    created_by=created_by,
                )
            )
        return jobs

    def create_and_parse_batch_group(
        self,
        batch_upload_id: str,
        group: dict,
        rule_ids: List[str],
        *,
        task_name: str = "",
        shared_batch_id: str = "",
        package_ids: Optional[List[str]] = None,
        created_by: Optional[JobCreator] = None,
    ) -> List[ReviewJob]:
        """从 PRT 分组创建并解析单个审核任务（二维 + 可选三维模型）。"""
        ensure_license()
        meta = self.get_batch_staged_meta(batch_upload_id)
        files = meta.get("files") or []
        if not files:
            raise FileNotFoundError(f"批量暂存无有效文件: {batch_upload_id}")

        drawing_path, model_paths = resolve_group_paths(files, group)
        bid = shared_batch_id or uuid4().hex[:12]
        staging_work = self.staging_dir / "resolve" / uuid4().hex
        pages = resolve_pages(drawing_path, staging_work, pages_spec="1")
        filename = str(
            group.get("drawing_filename") or group.get("model_filename") or Path(drawing_path).name
        )
        group_id = str(group.get("group_id") or "")
        primary_model = model_paths[0] if model_paths else ""

        job_logger(
            __name__,
            job_label=filename,
            stage="parse",
        ).info(
            "PRT 分组开始解析 drawing=%s models=%s",
            filename,
            [Path(p).name for p in model_paths] if model_paths else "-",
        )

        jobs: List[ReviewJob] = []
        for page in pages:
            jobs.append(
                self._parse_single_page(
                    page,
                    rule_ids,
                    source_filename=filename,
                    batch_id=bid,
                    task_name=task_name,
                    package_ids=package_ids,
                    prt_model_path=primary_model,
                    prt_model_paths=model_paths,
                    prt_group_id=group_id,
                    created_by=created_by,
                )
            )
        return jobs

    def _scan_ui_job_ids(self) -> List[str]:
        """全盘扫描一次，收集非评测 job_id（按目录 mtime 新→旧）。"""
        jobs_dir = self.cfg.jobs_dir
        if not jobs_dir.is_dir():
            return []
        entries: List[Tuple[float, str, str]] = []
        with os.scandir(jobs_dir) as it:
            for ent in it:
                if not ent.is_dir(follow_symlinks=False):
                    continue
                job_json = os.path.join(ent.path, "job.json")
                if not os.path.isfile(job_json):
                    continue
                try:
                    mtime = ent.stat(follow_symlinks=False).st_mtime
                except OSError:
                    continue
                entries.append((mtime, ent.name, job_json))
        entries.sort(key=lambda x: x[0], reverse=True)

        ids: List[str] = []
        for _mtime, name, job_json in entries:
            try:
                raw = Path(job_json).read_bytes()
            except OSError:
                continue
            if _raw_job_json_likely_eval(raw):
                continue
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError):
                continue
            if not isinstance(data, dict) or _job_data_is_eval(data):
                continue
            ids.append(name)
        return ids

    def list_jobs(self, *, include_eval: bool = True) -> List[ReviewJob]:
        """列出任务。

        ``include_eval=False``（Demo UI 默认）：先用字节快筛跳过海量评测 job，
        并缓存非 eval 的 id 列表；每次只重读这批 job.json，保证状态新鲜且秒级返回。
        """
        if not include_eval:
            with self._ui_job_ids_lock:
                ids = self._ui_job_ids
            if ids is None:
                ids = self._scan_ui_job_ids()
                with self._ui_job_ids_lock:
                    self._ui_job_ids = list(ids)
            jobs: List[ReviewJob] = []
            for jid in ids:
                data = self._read_job_json(jid)
                if data is None:
                    continue
                if _job_data_is_eval(data):
                    continue
                jobs.append(self._job_from_data(data, refresh=False))
            return jobs

        # include_eval=True：全量（评测台等）；不做 UI 缓存
        jobs_dir = self.cfg.jobs_dir
        if not jobs_dir.is_dir():
            return []
        entries: List[Tuple[float, str]] = []
        with os.scandir(jobs_dir) as it:
            for ent in it:
                if not ent.is_dir(follow_symlinks=False):
                    continue
                if not os.path.isfile(os.path.join(ent.path, "job.json")):
                    continue
                try:
                    mtime = ent.stat(follow_symlinks=False).st_mtime
                except OSError:
                    continue
                entries.append((mtime, ent.name))
        entries.sort(key=lambda x: x[0], reverse=True)
        out: List[ReviewJob] = []
        for _mtime, name in entries:
            data = self._read_job_json(name)
            if data is None:
                continue
            out.append(self._job_from_data(data, refresh=False))
        return out

    def list_jobs_for_task(self, job_id: str) -> List[ReviewJob]:
        """返回同一任务下的全部 job（批量任务按 batch_id 聚合，否则仅自身）。"""
        job = self.get_job(job_id)
        if job is None:
            return []
        if job.batch_id:
            # 与 job 同源：评测任务才扫 eval；UI 任务走非 eval 索引，避免拖慢
            include_eval = str(getattr(job, "origin", "") or "").strip().lower() == "eval"
            peers = [
                j for j in self.list_jobs(include_eval=include_eval) if j.batch_id == job.batch_id
            ]
            if len(peers) > 1:
                return sorted(peers, key=lambda j: (j.created_at, j.source_filename, j.page_1based))
        return [job]
