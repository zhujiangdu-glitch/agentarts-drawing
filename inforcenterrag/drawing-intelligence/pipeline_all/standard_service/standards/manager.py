"""[ASYNC-PIPELINE] 标准导入任务管理。

上传 PDF 后 daemon 线程跑切片→抽取→映射流水线；失败时 job 落盘 status=FAILED。
支持断点续跑：切片产物已在时可从 extract / mapping 重试，无需重新上传。
"""

from __future__ import annotations

import json
import logging
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional
from uuid import uuid4

from drawing_review_service.audit.clients import LlmClient
from drawing_review_service.config.loader import ReviewServiceConfig
from drawing_review_service.models.schemas import utc_now_iso
from drawing_review_service.rules.registry import RuleRegistry
from standard_service.standards.extract import extract_candidates_from_manifest, _should_process_slice
from standard_service.standards.map_rules import map_candidates_to_drafts
from standard_service.standards.models import DraftRule, StandardJob, StandardJobStatus
from standard_service.standards.publish import publish_draft_as_structured, publish_draft_rules
from standard_service.standards.slice_runner import run_standard_slice

logger = logging.getLogger(__name__)

ResumeStage = Literal["slice", "extract", "mapping"]


class SliceImageError(Exception):
    """切图下载定位失败（供 API 映射为明确 404）。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = str(code or "SLICE_IMAGE_ERROR")
        self.message = str(message or "切图不可用")


class StandardManager:
    def __init__(self, cfg: ReviewServiceConfig) -> None:
        self.cfg = cfg
        self.standards_dir = cfg.standards_dir
        self.standards_dir.mkdir(parents=True, exist_ok=True)
        self._locks: Dict[str, threading.Lock] = {}

    def _lock(self, standard_id: str) -> threading.Lock:
        if standard_id not in self._locks:
            self._locks[standard_id] = threading.Lock()
        return self._locks[standard_id]

    def _job_path(self, standard_id: str) -> Path:
        return self.standards_dir / standard_id / "standard.json"

    def _work_dir(self, standard_id: str) -> Path:
        return self.standards_dir / standard_id

    def _save(self, job: StandardJob) -> StandardJob:
        job.updated_at = utc_now_iso()
        path = self._job_path(job.standard_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(job.to_dict(), ensure_ascii=False, indent=2)
        tmp = path.with_name(f"{path.name}.tmp")
        tmp.write_text(payload, encoding="utf-8")
        tmp.replace(path)
        return job

    def _load(self, standard_id: str) -> Optional[StandardJob]:
        path = self._job_path(standard_id)
        if not path.is_file():
            return None
        last_err: Optional[Exception] = None
        for attempt in range(3):
            try:
                raw = path.read_text(encoding="utf-8")
                return StandardJob.from_dict(json.loads(raw))
            except json.JSONDecodeError as e:
                last_err = e
                if attempt < 2:
                    time.sleep(0.05)
                    continue
                logger.warning("standard.json 解析失败 standard_id=%s: %s", standard_id, e)
                raise last_err from e
        return None

    def list_standards(self) -> List[StandardJob]:
        jobs: List[StandardJob] = []
        if not self.standards_dir.is_dir():
            return jobs
        for d in sorted(self.standards_dir.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
            if d.is_dir() and (d / "standard.json").is_file():
                j = self._load(d.name)
                if j:
                    jobs.append(j)
        return jobs

    def get_standard(self, standard_id: str) -> Optional[StandardJob]:
        job = self._load(standard_id)
        if job is None:
            return None
        self._normalize_draft_properties(job)
        return job

    def _normalize_draft_properties(self, job: StandardJob) -> None:
        from standard_service.standards.property_normalize import normalize_draft_property

        for d in job.draft_rules:
            d.property = normalize_draft_property(
                d.property or "",
                grain=d.text_audit_grain,
                target=d.target_area_or_class,
            )

    def create_from_upload(
        self,
        filename: str,
        content: bytes,
        *,
        display_name: str = "",
    ) -> StandardJob:
        standard_id = uuid4().hex
        work = self._work_dir(standard_id)
        work.mkdir(parents=True, exist_ok=True)
        safe_name = Path(filename or "upload.pdf").name or "upload.pdf"
        pdf_path = work / safe_name
        pdf_path.write_bytes(content)
        work_pdf = pdf_path
        try:
            from drawing_review_service.parse.file_crypto_client import maybe_decrypt_staged_file

            crypto_meta = maybe_decrypt_staged_file(self.cfg, pdf_path)
            work_pdf = Path(str(crypto_meta.get("staged_path") or pdf_path))
        except Exception as e:
            # 与审图 staging 一致：file_crypto.enabled=true 时解密失败阻断，避免密文进切片
            if bool(getattr(self.cfg, "file_crypto_enabled", False)):
                shutil.rmtree(work, ignore_errors=True)
                raise ValueError(f"标准文件解密失败: {safe_name}: {e}") from e
            logger.warning("file_crypto 跳过，使用原文件: %s", e)
            work_pdf = pdf_path
        job = StandardJob(
            standard_id=standard_id,
            name=display_name.strip() or Path(safe_name).stem,
            source_filename=safe_name,
            source_pdf_path=str(work_pdf.resolve()),
            status=StandardJobStatus.UPLOADED,
            work_dir=str(work.resolve()),
        )
        self._save(job)
        self._start_pipeline(standard_id, start_from="slice")
        return job

    def _manifest_ready(self, job: StandardJob) -> bool:
        path = Path(job.slices_manifest_path or "")
        if path.is_file():
            return True
        alt = Path(job.work_dir or "") / "slice_output" / "slices_manifest.json"
        return alt.is_file()

    def _resolve_manifest_path(self, job: StandardJob) -> Path:
        path = Path(job.slices_manifest_path or "")
        if path.is_file():
            return path
        alt = Path(job.work_dir or "") / "slice_output" / "slices_manifest.json"
        if alt.is_file():
            return alt
        raise FileNotFoundError("切片清单不存在，无法从抽取续跑；请先完成切片或从切片重试")

    def _resolve_slice_out(self, job: StandardJob) -> Path:
        if job.slice_output_dir:
            p = Path(job.slice_output_dir)
            if p.is_dir():
                return p
        return Path(job.work_dir) / "slice_output"

    def resume_options(self, job: StandardJob) -> Dict[str, Any]:
        """UI 用：当前任务可从哪些阶段续跑（仅切片 / 抽取；映射随抽取一并重跑）。"""
        idle = job.status in (StandardJobStatus.FAILED, StandardJobStatus.READY)
        has_manifest = self._manifest_ready(job)
        return {
            "can_resume": idle,
            "can_resume_slice": idle,
            "can_resume_extract": idle and has_manifest,
            "recommended": (
                "extract" if idle and has_manifest else "slice" if idle else None
            ),
        }

    def resume(self, standard_id: str, *, from_stage: Optional[str] = None) -> StandardJob:
        """断点续跑。from_stage: slice | extract；空则按产物自动选。

        抽取阶段会连带重跑映射；不再单独提供「仅映射」续跑。
        """
        job = self._load(standard_id)
        if job is None:
            raise KeyError("标准不存在")
        if job.status in (
            StandardJobStatus.SLICING,
            StandardJobStatus.EXTRACTING,
            StandardJobStatus.MAPPING,
        ):
            raise ValueError(f"任务正在处理中（{job.status.value}），请稍后再试")
        opts = self.resume_options(job)
        if not opts["can_resume"]:
            raise ValueError(f"当前状态 {job.status.value} 不可续跑（仅 FAILED / READY）")
        stage = (from_stage or opts.get("recommended") or "slice").strip().lower()
        # 兼容旧客户端：mapping 升级为 extract（会连带映射）
        if stage == "mapping":
            stage = "extract"
        if stage not in ("slice", "extract"):
            raise ValueError("from_stage 须为 slice / extract")
        if stage == "extract" and not opts["can_resume_extract"]:
            raise ValueError("尚无切片产物，无法从抽取续跑")
        self._start_pipeline(standard_id, start_from=stage)  # type: ignore[arg-type]
        return self._load(standard_id) or job

    def _start_pipeline(self, standard_id: str, *, start_from: ResumeStage = "slice") -> None:
        threading.Thread(
            target=self._run_pipeline,
            args=(standard_id, start_from),
            daemon=True,
            name=f"std-{standard_id[:8]}-{start_from}",
        ).start()

    def _run_pipeline(self, standard_id: str, start_from: ResumeStage = "slice") -> None:
        with self._lock(standard_id):
            job = self._load(standard_id)
            if job is None:
                return
            try:
                if not self.cfg.llm_api_tokens:
                    raise ValueError(
                        "需要 LLM/VLM API Token。请设置环境变量 LLM_API_TOKEN、VLM_API_TOKENS 或 VLM_API_KEY，"
                        "或在 config/default.yaml 中配置 api_token / api_tokens。"
                    )

                job.error_message = ""
                self._save(job)

                def _set_progress(message: str, current: int = 0, total: int = 0) -> None:
                    job.progress_message = message
                    job.progress_current = int(current or 0)
                    job.progress_total = int(total or 0)
                    self._save(job)

                # —— 切片 ——
                if start_from == "slice":
                    job.status = StandardJobStatus.SLICING
                    _set_progress("正在按章节切分标准 PDF…")
                    slice_out = Path(job.work_dir) / "slice_output"
                    manifest_path, summary = run_standard_slice(Path(job.source_pdf_path), slice_out)
                    job.slice_output_dir = str(slice_out.resolve())
                    job.slices_manifest_path = str(manifest_path.resolve())
                    job.slice_count = int(summary.get("slice_count") or 0)
                    job.status = StandardJobStatus.SLICED
                    _set_progress(
                        f"切片完成，共 {job.slice_count} 个章节切片",
                        job.slice_count,
                        job.slice_count,
                    )
                else:
                    slice_out = self._resolve_slice_out(job)
                    manifest_path = self._resolve_manifest_path(job)
                    job.slice_output_dir = str(slice_out.resolve())
                    job.slices_manifest_path = str(manifest_path.resolve())
                    self._save(job)

                # —— 抽取候选 ——
                if start_from in ("slice", "extract"):
                    job.status = StandardJobStatus.EXTRACTING
                    _set_progress("切片完成，开始抽取条文…", 0, job.slice_count or 0)
                    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

                    _extract_progress_lock = threading.Lock()

                    def _on_extract_progress(cur: int, total: int, label: str) -> None:
                        tip = f" · {label}" if label else ""
                        with _extract_progress_lock:
                            job.status = StandardJobStatus.EXTRACTING
                            job.progress_message = f"条文抽取中（{cur}/{total}）{tip}"
                            job.progress_current = cur
                            job.progress_total = total
                            self._save(job)

                    extract_workers = int(
                        getattr(self.cfg, "standards_extract_max_workers", 3) or 3
                    )
                    candidates = extract_candidates_from_manifest(
                        manifest,
                        slice_out,
                        api_base_url=self.cfg.vlm_api_base_url,
                        model_name=self.cfg.vlm_model_name,
                        api_tokens=self.cfg.vlm_api_tokens,
                        api_token_entries=self.cfg.vlm_api_token_entries,
                        timeout_sec=self.cfg.vlm_timeout_sec,
                        retry=self.cfg.vlm_retry,
                        openai_compat=self.cfg.vlm_openai_compat,
                        on_progress=_on_extract_progress,
                        max_workers=extract_workers,
                    )
                    job.candidates = candidates
                    processable = sum(
                        1
                        for s in (manifest.get("slices") or [])
                        if isinstance(s, dict) and _should_process_slice(s)
                    )
                    if processable and not candidates:
                        raise ValueError(
                            f"候选条文抽取失败：{processable} 个切片均未产出候选。"
                            "请查看服务日志；若出现 401/403 则为 API Token 无效。"
                        )
                    _set_progress(
                        f"条文抽取完成，共 {len(candidates)} 条候选",
                        len(candidates),
                        len(candidates),
                    )
                else:
                    if not job.candidates:
                        raise ValueError("无候选条文，无法从映射续跑")

                # —— 映射草稿 ——
                job.status = StandardJobStatus.MAPPING
                published_drafts = [d for d in job.draft_rules if d.mapping_status == "published"]
                published_cids = {str(d.candidate_id) for d in published_drafts if d.candidate_id}
                for c in job.candidates:
                    if c.executable and c.candidate_id not in published_cids:
                        if c.mapping_status in ("needs_review", "deferred", "auto_mapped"):
                            c.mapping_status = "deferred"
                map_n = sum(1 for c in job.candidates if c.executable and c.mapping_status == "deferred")
                map_batch_size = int(getattr(self.cfg, "standards_map_batch_size", 6) or 6)
                map_workers = int(getattr(self.cfg, "standards_map_max_workers", 3) or 3)
                _set_progress(
                    f"条文抽取完成，正在生成草稿规则（待映射 {map_n} 条，批大小 {map_batch_size}）…",
                    0,
                    map_n,
                )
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
                _map_progress_lock = threading.Lock()

                def _on_map_progress(cur: int, total: int, label: str) -> None:
                    tip = f" · {label}" if label else ""
                    with _map_progress_lock:
                        job.status = StandardJobStatus.MAPPING
                        job.progress_message = (
                            f"草稿生成中（批次 {cur}/{total}，候选约 {map_n} 条）{tip}"
                        )
                        job.progress_current = cur
                        job.progress_total = total
                        self._save(job)

                new_drafts = map_candidates_to_drafts(
                    job.candidates,
                    standard_name=job.name,
                    standard_id=job.standard_id,
                    llm=llm,
                    source_filename=job.source_filename,
                    batch_size=map_batch_size,
                    max_workers=map_workers,
                    on_progress=_on_map_progress,
                )
                job.draft_rules = published_drafts + new_drafts
                job.status = StandardJobStatus.READY
                _set_progress(
                    f"草稿规则已生成，共 {len(job.draft_rules)} 条，请人工确认",
                    len(job.draft_rules),
                    len(job.draft_rules),
                )
                logger.info(
                    "标准 %s 处理完成(start_from=%s): candidates=%d drafts=%d",
                    job.name,
                    start_from,
                    len(job.candidates),
                    len(job.draft_rules),
                )
            except Exception as e:
                logger.exception("标准处理失败 %s (start_from=%s)", standard_id, start_from)
                job = self._load(standard_id)
                if job:
                    job.status = StandardJobStatus.FAILED
                    job.error_message = str(e)
                    job.progress_message = f"处理失败：{e}"
                    self._save(job)

    def get_slices_manifest(self, standard_id: str) -> Optional[Dict[str, Any]]:
        job = self._load(standard_id)
        if job is None:
            return None
        try:
            path = self._resolve_manifest_path(job)
        except FileNotFoundError:
            return None
        manifest = json.loads(path.read_text(encoding="utf-8"))
        slices = list(manifest.get("slices") or [])

        def _band_incomplete(s: Dict[str, Any]) -> bool:
            bands = s.get("page_bands")
            if not (isinstance(bands, list) and bands):
                return True
            first = bands[0] if isinstance(bands[0], dict) else {}
            return not first.get("box_pdf_pt")

        needs_bands = any(_band_incomplete(s) for s in slices)
        if needs_bands:
            try:
                from standard_service.standards.slice_runner import _ensure_paper2slices_path

                _ensure_paper2slices_path()
                from creat_md.backfill_page_bands import backfill_page_bands

                # path 父目录即 slice_output；缺依赖时 backfill 原样返回
                manifest = backfill_page_bands(path.parent, persist=True, force=False)
            except Exception:
                logger.exception(
                    "标准 %s 补写 page_bands 失败（不影响返回旧 manifest）",
                    standard_id,
                )
        return manifest

    def get_slice_image_path(self, standard_id: str, slice_id: str) -> Path:
        """按 standard_id + slice_id 定位切片主图绝对路径（供 HTTP 下载）。

        不依赖调用方共盘；路径仅在 standard-service 本机解析。
        """
        sid = str(standard_id or "").strip()
        slid = str(slice_id or "").strip()
        if not sid:
            raise SliceImageError("STANDARD_NOT_FOUND", "标准不存在")
        if not slid:
            raise SliceImageError("SLICE_NOT_FOUND", "切片不存在")

        job = self._load(sid)
        if job is None:
            raise SliceImageError("STANDARD_NOT_FOUND", "标准不存在")

        try:
            manifest_path = self._resolve_manifest_path(job)
        except FileNotFoundError as e:
            raise SliceImageError("SLICE_NOT_READY", "切片未就绪") from e

        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception as e:
            raise SliceImageError("SLICE_NOT_READY", "切片清单不可读") from e

        entry: Optional[Dict[str, Any]] = None
        for item in manifest.get("slices") or []:
            if not isinstance(item, dict):
                continue
            if str(item.get("slice_id") or "").strip() == slid:
                entry = item
                break
        if entry is None:
            raise SliceImageError("SLICE_NOT_FOUND", f"切片不存在: {slid}")

        rel = str(entry.get("image") or "").strip().replace("\\", "/")
        if not rel or entry.get("content_empty"):
            raise SliceImageError("SLICE_NO_IMAGE", "切片无图像")

        slice_out = self._resolve_slice_out(job).resolve()
        # 禁止 .. 逃逸出 slice_output
        candidate = (slice_out / rel).resolve()
        try:
            candidate.relative_to(slice_out)
        except ValueError as e:
            raise SliceImageError("SLICE_FILE_MISSING", "切片路径非法") from e
        if not candidate.is_file():
            raise SliceImageError("SLICE_FILE_MISSING", "切片文件缺失")
        return candidate

    def update_draft(self, standard_id: str, draft_id: str, **fields: Any) -> DraftRule:
        from standard_service.standards.property_normalize import normalize_draft_property

        job = self._load(standard_id)
        if job is None:
            raise KeyError("标准不存在")
        for d in job.draft_rules:
            if d.draft_id == draft_id:
                for k, v in fields.items():
                    if v is not None and hasattr(d, k):
                        setattr(d, k, v)
                d.property = normalize_draft_property(
                    d.property or "",
                    grain=d.text_audit_grain,
                    target=d.target_area_or_class,
                )
                self._save(job)
                return d
        raise KeyError("草稿不存在")

    def delete_draft(self, standard_id: str, draft_id: str) -> bool:
        job = self._load(standard_id)
        if job is None:
            raise KeyError("标准不存在")
        before = len(job.draft_rules)
        job.draft_rules = [d for d in job.draft_rules if d.draft_id != draft_id]
        if len(job.draft_rules) == before:
            raise KeyError("草稿不存在")
        self._save(job)
        return True

    def publish(
        self,
        standard_id: str,
        draft_ids: List[str],
        registry: RuleRegistry,
        *,
        package_id: str = "all_rules",
    ) -> Dict[str, Any]:
        job = self._load(standard_id)
        if job is None:
            raise KeyError("标准不存在")
        published, errors = publish_draft_rules(
            job, draft_ids, registry, package_id=package_id
        )
        self._save(job)
        return {"published_rule_ids": published, "errors": errors}

    def publish_structured(
        self,
        standard_id: str,
        draft_id: str,
        registry: RuleRegistry,
        *,
        package_id: str = "all_rules",
        review_area: str,
        conditions: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        job = self._load(standard_id)
        if job is None:
            raise KeyError("标准不存在")
        rule_id, err = publish_draft_as_structured(
            job,
            draft_id,
            registry,
            package_id=package_id,
            review_area=review_area,
            conditions=conditions,
        )
        self._save(job)
        if err:
            return {"published_rule_ids": [], "errors": [err]}
        return {"published_rule_ids": [rule_id] if rule_id else [], "errors": []}

    def delete_standard(self, standard_id: str) -> bool:
        d = self._work_dir(standard_id)
        if not d.is_dir():
            return False
        shutil.rmtree(d)
        self._locks.pop(standard_id, None)
        return True

    def summary_for_api(self, job: StandardJob) -> Dict[str, Any]:
        archived = [c for c in job.candidates if c.mapping_status == "archived"]
        deferred = [c for c in job.candidates if c.mapping_status == "deferred" and not c.executable]
        return {
            "standard_id": job.standard_id,
            "name": job.name,
            "source_filename": job.source_filename,
            "status": job.status.value,
            "error_message": job.error_message,
            "slice_count": job.slice_count,
            "candidate_count": len(job.candidates),
            "draft_count": len(job.draft_rules),
            "archived_count": len(archived) + len(deferred),
            "published_count": sum(1 for d in job.draft_rules if d.mapping_status == "published"),
            "progress_message": job.progress_message,
            "progress_current": job.progress_current,
            "progress_total": job.progress_total,
            "created_at": job.created_at,
            "updated_at": job.updated_at,
            "resume": self.resume_options(job),
        }
