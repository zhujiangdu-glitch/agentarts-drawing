"""模板字段配置数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

from drawing_review_service.models.schemas import utc_now_iso

FIELD_AREAS = ("title_block", "bom", "revisions", "additional_block")

FIELD_AREA_LABELS = {
    "title_block": "标题栏",
    "bom": "明细表",
    "revisions": "变更栏",
    "additional_block": "附加栏",
}

EXTRACT_MODULES = FIELD_AREAS


class TemplateStatus(str, Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    DONE = "done"
    FAILED = "failed"


class ExtractJobStatus(str, Enum):
    IDLE = "idle"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class StepStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


def empty_fields() -> Dict[str, List[str]]:
    return {k: [] for k in FIELD_AREAS}


@dataclass
class TemplateRecord:
    template_id: str
    filename: str
    uploaded_at: str
    status: str = TemplateStatus.PENDING.value
    pdf_path: str = ""
    extracted: Dict[str, List[str]] = field(default_factory=empty_fields)
    errors: Dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "template_id": self.template_id,
            "filename": self.filename,
            "uploaded_at": self.uploaded_at,
            "status": self.status,
            "pdf_path": self.pdf_path,
            "extracted": {k: list(self.extracted.get(k) or []) for k in FIELD_AREAS},
            "errors": dict(self.errors),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TemplateRecord":
        extracted = empty_fields()
        raw = data.get("extracted") or {}
        for k in FIELD_AREAS:
            extracted[k] = [str(x) for x in (raw.get(k) or []) if str(x).strip()]
        return cls(
            template_id=str(data.get("template_id") or ""),
            filename=str(data.get("filename") or ""),
            uploaded_at=str(data.get("uploaded_at") or ""),
            status=str(data.get("status") or TemplateStatus.PENDING.value),
            pdf_path=str(data.get("pdf_path") or ""),
            extracted=extracted,
            errors={str(k): str(v) for k, v in (data.get("errors") or {}).items()},
        )


@dataclass
class ExtractStep:
    template_id: str
    filename: str
    module: str
    status: str = StepStatus.PENDING.value
    fields_found: int = 0
    error: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "template_id": self.template_id,
            "filename": self.filename,
            "module": self.module,
            "module_label": FIELD_AREA_LABELS.get(self.module, self.module),
            "status": self.status,
            "fields_found": self.fields_found,
            "error": self.error,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ExtractStep":
        return cls(
            template_id=str(data.get("template_id") or ""),
            filename=str(data.get("filename") or ""),
            module=str(data.get("module") or ""),
            status=str(data.get("status") or StepStatus.PENDING.value),
            fields_found=int(data.get("fields_found") or 0),
            error=str(data.get("error") or ""),
        )


@dataclass
class ExtractJob:
    job_id: str
    status: str = ExtractJobStatus.IDLE.value
    current: Optional[Dict[str, str]] = None
    progress: Dict[str, int] = field(default_factory=lambda: {"done": 0, "total": 0})
    steps: List[ExtractStep] = field(default_factory=list)
    started_at: str = ""
    finished_at: str = ""
    error_message: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "job_id": self.job_id,
            "status": self.status,
            "current": self.current,
            "progress": dict(self.progress),
            "steps": [s.to_dict() for s in self.steps],
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "error_message": self.error_message,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ExtractJob":
        steps = [ExtractStep.from_dict(s) for s in (data.get("steps") or []) if isinstance(s, dict)]
        return cls(
            job_id=str(data.get("job_id") or ""),
            status=str(data.get("status") or ExtractJobStatus.IDLE.value),
            current=data.get("current") if isinstance(data.get("current"), dict) else None,
            progress={
                "done": int((data.get("progress") or {}).get("done") or 0),
                "total": int((data.get("progress") or {}).get("total") or 0),
            },
            steps=steps,
            started_at=str(data.get("started_at") or ""),
            finished_at=str(data.get("finished_at") or ""),
            error_message=str(data.get("error_message") or ""),
        )


@dataclass
class TemplateConfig:
    version: int = 1
    updated_at: str = field(default_factory=utc_now_iso)
    fields: Dict[str, List[str]] = field(default_factory=empty_fields)
    templates: List[TemplateRecord] = field(default_factory=list)
    active_job: Optional[ExtractJob] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "version": self.version,
            "updated_at": self.updated_at,
            "fields": {k: list(self.fields.get(k) or []) for k in FIELD_AREAS},
            "templates": [t.to_dict() for t in self.templates],
            "active_job": self.active_job.to_dict() if self.active_job else None,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TemplateConfig":
        fields = empty_fields()
        raw_fields = data.get("fields") or {}
        for k in FIELD_AREAS:
            fields[k] = [str(x) for x in (raw_fields.get(k) or []) if str(x).strip()]
        templates = [TemplateRecord.from_dict(t) for t in (data.get("templates") or []) if isinstance(t, dict)]
        active_raw = data.get("active_job")
        active_job = ExtractJob.from_dict(active_raw) if isinstance(active_raw, dict) else None
        return cls(
            version=int(data.get("version") or 1),
            updated_at=str(data.get("updated_at") or utc_now_iso()),
            fields=fields,
            templates=templates,
            active_job=active_job,
        )
