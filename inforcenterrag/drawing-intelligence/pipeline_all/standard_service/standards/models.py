"""标准导入（国标/企标）数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Literal, Optional

from drawing_review_service.models.schemas import utc_now_iso

Applicability = Literal[
    "TEXT_AREA",
    "ANNOTATION_ATTR",
    "DOCUMENT",
    "FEATURE_GEOMETRY",
    "UNKNOWN_ANNOTATION",
]

MappingStatus = Literal[
    "auto_mapped",
    "needs_review",
    "deferred",
    "archived",
    "published",
    "rejected",
]


class StandardJobStatus(str, Enum):
    UPLOADED = "UPLOADED"
    SLICING = "SLICING"
    SLICED = "SLICED"
    EXTRACTING = "EXTRACTING"
    MAPPING = "MAPPING"
    READY = "READY"
    FAILED = "FAILED"


@dataclass
class ReferenceImage:
    """切片内图/表资产，可作为规则正例参考图。"""

    path: str
    description: str = ""
    asset_id: str = ""
    label: str = ""

    def to_dict(self) -> Dict[str, str]:
        return {
            "path": self.path,
            "description": self.description,
            "asset_id": self.asset_id,
            "label": self.label,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ReferenceImage":
        return cls(
            path=str(data.get("path") or ""),
            description=str(data.get("description") or ""),
            asset_id=str(data.get("asset_id") or ""),
            label=str(data.get("label") or ""),
        )


@dataclass
class StandardCandidate:
    candidate_id: str
    slice_id: str
    section_key: str
    title_path: List[str]
    clause_ref: str
    requirement_text: str
    applicability: Applicability
    executable: bool
    executable_reason: str = ""
    mapping_status: MappingStatus = "deferred"
    reference_images: List[ReferenceImage] = field(default_factory=list)
    raw_extract: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "slice_id": self.slice_id,
            "section_key": self.section_key,
            "title_path": self.title_path,
            "clause_ref": self.clause_ref,
            "requirement_text": self.requirement_text,
            "applicability": self.applicability,
            "executable": self.executable,
            "executable_reason": self.executable_reason,
            "mapping_status": self.mapping_status,
            "reference_images": [x.to_dict() for x in self.reference_images],
            "raw_extract": self.raw_extract,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "StandardCandidate":
        return cls(
            candidate_id=str(data["candidate_id"]),
            slice_id=str(data.get("slice_id") or ""),
            section_key=str(data.get("section_key") or ""),
            title_path=list(data.get("title_path") or []),
            clause_ref=str(data.get("clause_ref") or ""),
            requirement_text=str(data.get("requirement_text") or ""),
            applicability=data.get("applicability") or "DOCUMENT",  # type: ignore[assignment]
            executable=bool(data.get("executable", False)),
            executable_reason=str(data.get("executable_reason") or ""),
            mapping_status=data.get("mapping_status") or "deferred",  # type: ignore[assignment]
            reference_images=[ReferenceImage.from_dict(x) for x in data.get("reference_images") or []],
            raw_extract=dict(data.get("raw_extract") or {}),
        )


@dataclass
class DraftRule:
    draft_id: str
    candidate_id: str
    name: str
    rule_type: str
    target_area_or_class: str
    audit_prompt: str
    severity: str = "WARNING"
    text_audit_grain: str = "area"
    property: str = ""
    drawing_formats: List[str] = field(default_factory=lambda: ["PDF"])
    modification_suggestion: str = ""
    mapping_status: MappingStatus = "needs_review"
    positive_refs: List[ReferenceImage] = field(default_factory=list)
    published_rule_id: str = ""
    provenance: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        grain = str(self.text_audit_grain or "area").strip().lower()
        if grain not in ("area", "item"):
            grain = "area"
        formats = [str(x).strip() for x in (self.drawing_formats or []) if str(x).strip()]
        if not formats:
            formats = ["PDF"]
        return {
            "draft_id": self.draft_id,
            "candidate_id": self.candidate_id,
            "name": self.name,
            "rule_type": self.rule_type,
            "target_area_or_class": self.target_area_or_class,
            "audit_prompt": self.audit_prompt,
            "severity": self.severity,
            "text_audit_grain": grain,
            "property": str(self.property or ""),
            "drawing_formats": formats,
            "modification_suggestion": str(self.modification_suggestion or ""),
            "mapping_status": self.mapping_status,
            "positive_refs": [x.to_dict() for x in self.positive_refs],
            "published_rule_id": self.published_rule_id,
            "provenance": self.provenance,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "DraftRule":
        grain = str(data.get("text_audit_grain") or "area").strip().lower()
        if grain not in ("area", "item"):
            grain = "area"
        formats = [str(x).strip() for x in (data.get("drawing_formats") or []) if str(x).strip()]
        if not formats:
            formats = ["PDF"]
        return cls(
            draft_id=str(data["draft_id"]),
            candidate_id=str(data.get("candidate_id") or ""),
            name=str(data.get("name") or ""),
            rule_type=str(data.get("rule_type") or ""),
            target_area_or_class=str(data.get("target_area_or_class") or ""),
            audit_prompt=str(data.get("audit_prompt") or ""),
            severity=str(data.get("severity") or "WARNING"),
            text_audit_grain=grain,
            property=str(data.get("property") or ""),
            drawing_formats=formats,
            modification_suggestion=str(data.get("modification_suggestion") or ""),
            mapping_status=data.get("mapping_status") or "needs_review",  # type: ignore[assignment]
            positive_refs=[ReferenceImage.from_dict(x) for x in data.get("positive_refs") or []],
            published_rule_id=str(data.get("published_rule_id") or ""),
            provenance=dict(data.get("provenance") or {}),
        )


@dataclass
class StandardJob:
    standard_id: str
    name: str
    source_filename: str
    source_pdf_path: str
    status: StandardJobStatus = StandardJobStatus.UPLOADED
    work_dir: str = ""
    slice_output_dir: str = ""
    slices_manifest_path: str = ""
    error_message: str = ""
    slice_count: int = 0
    progress_message: str = ""
    progress_current: int = 0
    progress_total: int = 0
    candidates: List[StandardCandidate] = field(default_factory=list)
    draft_rules: List[DraftRule] = field(default_factory=list)
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "standard_id": self.standard_id,
            "name": self.name,
            "source_filename": self.source_filename,
            "source_pdf_path": self.source_pdf_path,
            "status": self.status.value,
            "work_dir": self.work_dir,
            "slice_output_dir": self.slice_output_dir,
            "slices_manifest_path": self.slices_manifest_path,
            "error_message": self.error_message,
            "slice_count": self.slice_count,
            "progress_message": self.progress_message,
            "progress_current": self.progress_current,
            "progress_total": self.progress_total,
            "candidates": [c.to_dict() for c in self.candidates],
            "draft_rules": [d.to_dict() for d in self.draft_rules],
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "StandardJob":
        return cls(
            standard_id=str(data["standard_id"]),
            name=str(data.get("name") or ""),
            source_filename=str(data.get("source_filename") or ""),
            source_pdf_path=str(data.get("source_pdf_path") or ""),
            status=StandardJobStatus(str(data.get("status") or StandardJobStatus.UPLOADED.value)),
            work_dir=str(data.get("work_dir") or ""),
            slice_output_dir=str(data.get("slice_output_dir") or ""),
            slices_manifest_path=str(data.get("slices_manifest_path") or ""),
            error_message=str(data.get("error_message") or ""),
            slice_count=int(data.get("slice_count") or 0),
            progress_message=str(data.get("progress_message") or ""),
            progress_current=int(data.get("progress_current") or 0),
            progress_total=int(data.get("progress_total") or 0),
            candidates=[StandardCandidate.from_dict(c) for c in data.get("candidates") or []],
            draft_rules=[DraftRule.from_dict(d) for d in data.get("draft_rules") or []],
            created_at=str(data.get("created_at") or utc_now_iso()),
            updated_at=str(data.get("updated_at") or utc_now_iso()),
        )
