"""图纸模板字段配置管理。"""

from __future__ import annotations

import json
import logging
import re
import shutil
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from uuid import uuid4

from drawing_review_service.config.loader import ReviewServiceConfig
from drawing_review_service.models.schemas import utc_now_iso
from drawing_review_service.parse.input_resolver import (
    IMAGE_EXTENSIONS,
    is_image_path,
    is_pdf_path,
    normalize_raster_image,
    rasterize_pdf_page,
)
from config_schema_service.template_config.extractor import extract_module_fields, merge_field_lists, validate_area
from config_schema_service.template_config.models import (
    EXTRACT_MODULES,
    FIELD_AREA_LABELS,
    FIELD_AREAS,
    ExtractJob,
    ExtractJobStatus,
    ExtractStep,
    StepStatus,
    TemplateConfig,
    TemplateRecord,
    TemplateStatus,
)

logger = logging.getLogger(__name__)

_SAFE_NAME = re.compile(r"[^\w.\-()\u4e00-\u9fff]+", re.UNICODE)


class TemplateConfigManager:
    def __init__(self, cfg: ReviewServiceConfig) -> None:
        self.cfg = cfg
        self.config_dir = cfg.template_config_dir
        self.config_path = self.config_dir / "config.json"  # 本机：模板 + 字段增量
        self.builtin_fields_path = self.config_dir / "fields.builtin.json"
        self.templates_dir = self.config_dir / "templates"
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self.templates_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._job_lock = threading.Lock()
        # 抽取跑在 daemon 线程：进程重启后磁盘上可能残留 status=running 的僵尸任务
        self._recover_orphaned_running_job()

    def _recover_orphaned_running_job(self) -> None:
        """服务启动时把未完成的 running 任务标为失败，避免前端一直显示卡住。"""
        with self._lock:
            config = self._load()
            job = config.active_job
            if not job or job.status != ExtractJobStatus.RUNNING.value:
                return
            msg = "服务重启或任务线程已中断，解析未完成"
            job.status = ExtractJobStatus.FAILED.value
            job.error_message = msg
            job.finished_at = utc_now_iso()
            job.current = None
            for step in job.steps:
                if step.status in (StepStatus.PENDING.value, StepStatus.RUNNING.value):
                    step.status = StepStatus.FAILED.value
                    step.error = msg
            job.progress["done"] = sum(
                1
                for s in job.steps
                if s.status in (StepStatus.DONE.value, StepStatus.FAILED.value)
            )
            tid_set = {s.template_id for s in job.steps}
            for rec in config.templates:
                if rec.template_id in tid_set and rec.status in (
                    TemplateStatus.PENDING.value,
                    TemplateStatus.PROCESSING.value,
                ):
                    rec.status = TemplateStatus.FAILED.value
                    rec.errors.setdefault("job", msg)
            self._save(config)
            logger.warning(
                "已清理残留模板抽取任务 job=%s（原进度 %s/%s）",
                job.job_id,
                job.progress.get("done"),
                job.progress.get("total"),
            )

    def _load_builtin_fields(self) -> Dict[str, List[str]]:
        out = {k: [] for k in FIELD_AREAS}
        if not self.builtin_fields_path.is_file():
            return out
        try:
            data = json.loads(self.builtin_fields_path.read_text(encoding="utf-8"))
        except Exception as e:
            logger.warning("读取出厂字段种子失败: %s", e)
            return out
        if not isinstance(data, dict):
            return out
        for k in FIELD_AREAS:
            raw = data.get(k) or []
            if isinstance(raw, list):
                out[k] = merge_field_lists([str(x).strip() for x in raw if str(x).strip()])
        return out

    def _load_raw(self) -> Dict[str, Any]:
        if not self.config_path.is_file():
            return {
                "version": 1,
                "updated_at": "",
                "fields": {k: [] for k in FIELD_AREAS},
                "hidden_fields": {k: [] for k in FIELD_AREAS},
                "templates": [],
                "active_job": None,
            }
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("not dict")
        except Exception as e:
            logger.warning("读取模板配置失败，使用空配置: %s", e)
            return {
                "version": 1,
                "updated_at": "",
                "fields": {k: [] for k in FIELD_AREAS},
                "hidden_fields": {k: [] for k in FIELD_AREAS},
                "templates": [],
                "active_job": None,
            }
        # 兼容旧文件：仅有 fields 全量、无 hidden_fields
        hidden = data.get("hidden_fields")
        if not isinstance(hidden, dict):
            hidden = {k: [] for k in FIELD_AREAS}
            # 旧全量 fields：拆成 extras = fields - builtin
            builtin = self._load_builtin_fields()
            old_fields = data.get("fields") if isinstance(data.get("fields"), dict) else {}
            extras = {k: [] for k in FIELD_AREAS}
            for k in FIELD_AREAS:
                bset = set(builtin.get(k) or [])
                for name in old_fields.get(k) or []:
                    s = str(name).strip()
                    if s and s not in bset:
                        extras[k].append(s)
            data["fields"] = extras
            data["hidden_fields"] = hidden
        else:
            for k in FIELD_AREAS:
                hidden.setdefault(k, [])
        data["hidden_fields"] = {
            k: [str(x).strip() for x in (hidden.get(k) or []) if str(x).strip()]
            for k in FIELD_AREAS
        }
        fields = data.get("fields") if isinstance(data.get("fields"), dict) else {}
        data["fields"] = {
            k: merge_field_lists([str(x).strip() for x in (fields.get(k) or []) if str(x).strip()])
            for k in FIELD_AREAS
        }
        return data

    def _effective_fields(self, raw: Dict[str, Any]) -> Dict[str, List[str]]:
        builtin = self._load_builtin_fields()
        hidden = raw.get("hidden_fields") or {}
        extras = raw.get("fields") or {}
        out: Dict[str, List[str]] = {}
        for k in FIELD_AREAS:
            hide = {str(x) for x in (hidden.get(k) or [])}
            base = [x for x in (builtin.get(k) or []) if x not in hide]
            extra = [x for x in (extras.get(k) or []) if x and x not in base]
            out[k] = merge_field_lists(base, extra)
        return out

    def _load(self) -> TemplateConfig:
        raw = self._load_raw()
        cfg = TemplateConfig.from_dict(raw)
        cfg.fields = self._effective_fields(raw)
        return cfg

    def _save_raw(self, raw: Dict[str, Any]) -> None:
        raw = dict(raw)
        raw["updated_at"] = utc_now_iso()
        raw["version"] = int(raw.get("version") or 1)
        # 不写出厂全量，只持久化 extras + hidden + templates
        payload = {
            "version": raw["version"],
            "updated_at": raw["updated_at"],
            "fields": {
                k: list((raw.get("fields") or {}).get(k) or []) for k in FIELD_AREAS
            },
            "hidden_fields": {
                k: list((raw.get("hidden_fields") or {}).get(k) or []) for k in FIELD_AREAS
            },
            "templates": raw.get("templates") or [],
            "active_job": raw.get("active_job"),
        }
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _save(self, config: TemplateConfig) -> TemplateConfig:
        """持久化本机配置：字段拆成 extras+hidden，模板/任务照写。"""
        raw = self._load_raw()
        builtin = self._load_builtin_fields()
        extras: Dict[str, List[str]] = {}
        hidden: Dict[str, List[str]] = {}
        for k in FIELD_AREAS:
            effective = list(config.fields.get(k) or [])
            b = list(builtin.get(k) or [])
            bset = set(b)
            eset = set(effective)
            hidden[k] = [x for x in b if x not in eset]
            extras[k] = [x for x in effective if x not in bset]
        raw["fields"] = extras
        raw["hidden_fields"] = hidden
        raw["templates"] = [t.to_dict() for t in config.templates]
        raw["active_job"] = config.active_job.to_dict() if config.active_job else None
        self._save_raw(raw)
        config.updated_at = str(raw.get("updated_at") or utc_now_iso())
        config.fields = self._effective_fields(raw)
        return config

    def _save_fields_delta(
        self,
        *,
        extras: Dict[str, List[str]],
        hidden: Dict[str, List[str]],
    ) -> TemplateConfig:
        raw = self._load_raw()
        raw["fields"] = {k: list(extras.get(k) or []) for k in FIELD_AREAS}
        raw["hidden_fields"] = {k: list(hidden.get(k) or []) for k in FIELD_AREAS}
        self._save_raw(raw)
        return self._load()

    def _safe_filename(self, name: str) -> str:
        stem = Path(name).name
        return _SAFE_NAME.sub("_", stem) or "template.pdf"

    def get_config(self) -> TemplateConfig:
        with self._lock:
            return self._load()

    def _payload_from_config(self, config: TemplateConfig) -> Dict[str, Any]:
        job = config.active_job
        return {
            "version": config.version,
            "updated_at": config.updated_at,
            "fields": {k: list(config.fields.get(k) or []) for k in config.fields},
            "templates": [t.to_dict() for t in config.templates],
            "job": job.to_dict() if job else None,
            "area_labels": dict(FIELD_AREA_LABELS),
        }

    def api_payload(self) -> Dict[str, Any]:
        with self._lock:
            return self._payload_from_config(self._load())

    def is_job_running(self) -> bool:
        config = self.get_config()
        job = config.active_job
        return bool(job and job.status == ExtractJobStatus.RUNNING.value)

    def upload_templates(self, files: List[Tuple[str, bytes]]) -> Dict[str, Any]:
        if not files:
            raise ValueError("请至少上传一个 PDF / 图片文件")
        allowed = {".pdf"} | {ext.lower() for ext in IMAGE_EXTENSIONS}
        with self._job_lock:
            if self.is_job_running():
                raise RuntimeError("已有解析任务进行中，请稍候再上传")

            config = self._load()
            new_records: List[TemplateRecord] = []
            for filename, content in files:
                suffix = Path(filename).suffix.lower()
                if suffix not in allowed:
                    raise ValueError(
                        f"仅支持 PDF / 图片（{', '.join(sorted(allowed))}）: {filename}"
                    )
                if not content:
                    raise ValueError(f"文件为空: {filename}")
                template_id = uuid4().hex[:12]
                work = self.templates_dir / template_id
                work.mkdir(parents=True, exist_ok=True)
                safe_name = self._safe_filename(filename)
                src_path = work / safe_name
                src_path.write_bytes(content)
                work_src = src_path
                try:
                    from drawing_review_service.parse.file_crypto_client import (
                        maybe_decrypt_staged_file,
                    )

                    crypto_meta = maybe_decrypt_staged_file(self.cfg, src_path)
                    work_src = Path(str(crypto_meta.get("staged_path") or src_path))
                except Exception as e:
                    # 与审图/标准一致：file_crypto.enabled=true 时解密失败阻断
                    if bool(getattr(self.cfg, "file_crypto_enabled", False)):
                        shutil.rmtree(work, ignore_errors=True)
                        raise ValueError(f"配置模板解密失败: {safe_name}: {e}") from e
                    logger.warning("file_crypto 跳过，使用原文件: %s", e)
                    work_src = src_path
                record = TemplateRecord(
                    template_id=template_id,
                    filename=filename,
                    uploaded_at=utc_now_iso(),
                    status=TemplateStatus.PENDING.value,
                    pdf_path=str(work_src.resolve()),
                )
                config.templates.append(record)
                new_records.append(record)

            steps: List[ExtractStep] = []
            for rec in new_records:
                for module in EXTRACT_MODULES:
                    steps.append(
                        ExtractStep(
                            template_id=rec.template_id,
                            filename=rec.filename,
                            module=module,
                            status=StepStatus.PENDING.value,
                        )
                    )

            job = ExtractJob(
                job_id=uuid4().hex[:12],
                status=ExtractJobStatus.RUNNING.value,
                current=None,
                progress={"done": 0, "total": len(steps)},
                steps=steps,
                started_at=utc_now_iso(),
            )
            config.active_job = job
            self._save(config)
            payload = self._payload_from_config(config)

            template_ids = [r.template_id for r in new_records]
            threading.Thread(
                target=self._run_extract_job,
                args=(job.job_id, template_ids),
                daemon=True,
                name=f"tplcfg-{job.job_id[:8]}",
            ).start()
            return payload

    def _run_extract_job(self, job_id: str, template_ids: List[str]) -> None:
        try:
            if not self.cfg.vlm_api_tokens:
                raise ValueError(
                    "需要 VLM API Token。请设置环境变量 VLM_API_TOKEN、VLM_API_TOKENS 或 LLM_API_TOKEN。"
                )
            for template_id in template_ids:
                self._process_template(job_id, template_id)
            with self._lock:
                config = self._load()
                job = config.active_job
                if job and job.job_id == job_id:
                    job.status = ExtractJobStatus.DONE.value
                    job.current = None
                    job.finished_at = utc_now_iso()
                    failed_steps = [s for s in job.steps if s.status == StepStatus.FAILED.value]
                    if failed_steps and len(failed_steps) == len(job.steps):
                        job.status = ExtractJobStatus.FAILED.value
                        job.error_message = "全部模块解析失败"
                    self._save(config)
        except Exception as e:
            logger.exception("模板字段抽取任务失败 job=%s", job_id)
            with self._lock:
                config = self._load()
                job = config.active_job
                if job and job.job_id == job_id:
                    job.status = ExtractJobStatus.FAILED.value
                    job.error_message = str(e)
                    job.finished_at = utc_now_iso()
                    job.current = None
                    self._save(config)

    def _process_template(self, job_id: str, template_id: str) -> None:
        with self._lock:
            config = self._load()
            record = next((t for t in config.templates if t.template_id == template_id), None)
            if record is None:
                source_path = ""
            else:
                record.status = TemplateStatus.PROCESSING.value
                self._save(config)
                source_path = record.pdf_path
        if not source_path:
            self._mark_template_failed(job_id, template_id, f"模板记录不存在: {template_id}")
            return

        work = self.templates_dir / template_id
        raster_path = work / "page_001.png"
        try:
            src = Path(source_path)
            if is_pdf_path(src):
                rasterize_pdf_page(src, 0, raster_path)
            elif is_image_path(src):
                normalize_raster_image(src, raster_path)
            else:
                raise ValueError(f"不支持的文件类型: {src.suffix}")
        except Exception as e:
            self._mark_template_failed(job_id, template_id, str(e))
            return

        for module in EXTRACT_MODULES:
            self._run_module_step(job_id, template_id, str(raster_path), module)

        with self._lock:
            config = self._load()
            record = next((t for t in config.templates if t.template_id == template_id), None)
            if record is None:
                return
            failed = [m for m in EXTRACT_MODULES if record.errors.get(m)]
            if failed and len(failed) == len(EXTRACT_MODULES):
                record.status = TemplateStatus.FAILED.value
            else:
                record.status = TemplateStatus.DONE.value
            self._save(config)

    def _run_module_step(
        self,
        job_id: str,
        template_id: str,
        image_path: str,
        module: str,
    ) -> None:
        with self._lock:
            config = self._load()
            job = config.active_job
            record = next((t for t in config.templates if t.template_id == template_id), None)
            if job is None or job.job_id != job_id or record is None:
                return
            step = next(
                (s for s in job.steps if s.template_id == template_id and s.module == module),
                None,
            )
            if step is None:
                return
            step.status = StepStatus.RUNNING.value
            job.current = {
                "template_id": template_id,
                "filename": record.filename,
                "module": module,
                "module_label": FIELD_AREA_LABELS.get(module, module),
            }
            self._save(config)

        fields: List[str] = []
        err = ""
        try:
            fields = extract_module_fields(
                image_path,
                module,
                api_base_url=self.cfg.vlm_api_base_url,
                model_name=self.cfg.vlm_model_name,
                api_tokens=self.cfg.vlm_api_tokens,
                timeout_sec=self.cfg.vlm_timeout_sec,
                retry=self.cfg.vlm_retry,
                openai_compat=self.cfg.vlm_openai_compat,
            )
        except Exception as e:
            err = str(e)
            logger.warning("模板字段抽取失败 %s/%s: %s", template_id, module, e)

        with self._lock:
            config = self._load()
            job = config.active_job
            record = next((t for t in config.templates if t.template_id == template_id), None)
            if job is None or job.job_id != job_id or record is None:
                return
            step = next(
                (s for s in job.steps if s.template_id == template_id and s.module == module),
                None,
            )
            if step is None:
                return
            if err:
                step.status = StepStatus.FAILED.value
                step.error = err
                step.fields_found = 0
                record.errors[module] = err
            else:
                step.status = StepStatus.DONE.value
                step.fields_found = len(fields)
                step.error = ""
                record.extracted[module] = fields
                record.errors.pop(module, None)
                config.fields[module] = merge_field_lists(config.fields.get(module) or [], fields)
            job.progress["done"] = sum(
                1 for s in job.steps if s.status in (StepStatus.DONE.value, StepStatus.FAILED.value)
            )
            self._save(config)

    def _mark_template_failed(self, job_id: str, template_id: str, message: str) -> None:
        with self._lock:
            config = self._load()
            job = config.active_job
            record = next((t for t in config.templates if t.template_id == template_id), None)
            if record:
                record.status = TemplateStatus.FAILED.value
                record.errors["pdf"] = message
            if job and job.job_id == job_id:
                for step in job.steps:
                    if step.template_id == template_id and step.status == StepStatus.PENDING.value:
                        step.status = StepStatus.FAILED.value
                        step.error = message
                job.progress["done"] = sum(
                    1
                    for s in job.steps
                    if s.status in (StepStatus.DONE.value, StepStatus.FAILED.value)
                )
            self._save(config)

    def update_fields(
        self,
        area: str,
        *,
        fields: Optional[List[str]] = None,
        add_field: Optional[str] = None,
        clear: bool = False,
    ) -> Dict[str, Any]:
        area = validate_area(area)
        with self._lock:
            config = self._load()
            builtin = self._load_builtin_fields()
            if clear:
                config.fields[area] = []
            elif fields is not None:
                config.fields[area] = merge_field_lists(fields)
            elif add_field is not None:
                name = add_field.strip()
                if not name:
                    raise ValueError("字段名不能为空")
                config.fields[area] = merge_field_lists(config.fields.get(area) or [], [name])
            else:
                raise ValueError("请指定 fields、add_field 或 clear")
            # 保证出厂字段顺序：未隐藏的 builtin 在前
            if not clear and fields is None and add_field is not None:
                pass
            elif not clear:
                desired = list(config.fields.get(area) or [])
                b = builtin.get(area) or []
                hide = {x for x in b if x not in desired}
                head = [x for x in b if x not in hide]
                tail = [x for x in desired if x not in head]
                config.fields[area] = merge_field_lists(head, tail)
            self._save(config)
            return self._payload_from_config(config)

    def delete_template(self, template_id: str) -> Dict[str, Any]:
        with self._lock:
            config = self._load()
            before = len(config.templates)
            config.templates = [t for t in config.templates if t.template_id != template_id]
            if len(config.templates) == before:
                raise KeyError("模板不存在")
            work = self.templates_dir / template_id
            if work.is_dir():
                shutil.rmtree(work, ignore_errors=True)
            # 删除正在解析的模板时，避免 active_job 永远卡在 running
            job = config.active_job
            if job and job.status == ExtractJobStatus.RUNNING.value:
                related = [s for s in job.steps if s.template_id == template_id]
                if related:
                    msg = f"模板已删除: {template_id}"
                    for step in related:
                        if step.status in (StepStatus.PENDING.value, StepStatus.RUNNING.value):
                            step.status = StepStatus.FAILED.value
                            step.error = msg
                    job.progress["done"] = sum(
                        1
                        for s in job.steps
                        if s.status in (StepStatus.DONE.value, StepStatus.FAILED.value)
                    )
                    still_open = any(
                        s.status in (StepStatus.PENDING.value, StepStatus.RUNNING.value)
                        for s in job.steps
                    )
                    if not still_open:
                        job.status = ExtractJobStatus.FAILED.value
                        job.error_message = msg
                        job.finished_at = utc_now_iso()
                        job.current = None
            self._save(config)
            return self._payload_from_config(config)
