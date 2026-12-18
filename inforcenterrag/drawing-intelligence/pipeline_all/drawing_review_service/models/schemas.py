"""审核服务核心数据结构。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional
from uuid import uuid4

from drawing_review_service.models.parse_state import (
    AuditTrackState,
    FriendlyReminderState,
    ParseTrackState,
)
from pipeline_shared.text_area import TEXT_AREA_LABELS, TEXT_AREA_TARGETS, TextAreaData

# 兼容历史导入：其它模块从 schemas 取文本区常量
__all_text_area_reexports = (TEXT_AREA_LABELS, TEXT_AREA_TARGETS)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class RuleType(str, Enum):
    TEXT_AREA = "TEXT_AREA"
    KNOWN_ANNOTATION = "KNOWN_ANNOTATION"


class JobStatus(str, Enum):
    PENDING = "PENDING"
    PARSING = "PARSING"
    PARSED = "PARSED"
    AUDITING = "AUDITING"
    DONE = "DONE"
    FAILED = "FAILED"


class Severity(str, Enum):
    ERROR = "ERROR"
    WARNING = "WARNING"
    INFO = "INFO"


KNOWN_ANNOTATION_CLASSES = frozenset({"gdt", "dimension", "hole", "roughness"})

RULE_SOURCE_VALUES = frozenset(
    {
        "national_standard",
        "industry_standard",
        "enterprise_standard",
        "personal_experience",
        "standard_management",
    }
)

RULE_SOURCE_LABELS: Dict[str, str] = {
    "national_standard": "国家标准",
    "industry_standard": "行业标准",
    "enterprise_standard": "企业标准",
    "personal_experience": "个人经验",
    "standard_management": "标准管理",
}

# 标准管理模块 publish 写入的固定规则来源
RULE_SOURCE_STANDARD_MANAGEMENT = "standard_management"

ANNOTATION_CLASS_LABELS: Dict[str, str] = {
    "gdt": "形位公差",
    "dimension": "叠放公差尺寸",
    "hole": "复合孔标注",
    "roughness": "表面粗糙度",
}


@dataclass
class FewShotExample:
    img_path: str
    description: str

    def to_dict(self) -> Dict[str, str]:
        return {"img_path": self.img_path, "description": self.description}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "FewShotExample":
        return cls(img_path=str(data.get("img_path") or ""), description=str(data.get("description") or ""))


# Rule / NaturalLanguageRule / StructuredRule 见文件末尾 re-export（rule_model.py）


@dataclass
class AnnotationRecord:
    annotation_id: str
    source: Literal["YOLO", "OCR", "CAD"]
    class_name: str
    bbox: List[float]
    region: str
    content: str
    crop_path: str
    vlm_json: Optional[Dict[str, Any]] = None
    confidence: float = 0.0
    vlm_summary: str = ""
    attribute_ids: List[str] = field(default_factory=list)
    attributes_zh: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "annotation_id": self.annotation_id,
            "source": self.source,
            "class_name": self.class_name,
            "bbox": self.bbox,
            "region": self.region,
            "content": self.content,
            "crop_path": self.crop_path,
            "vlm_json": self.vlm_json,
            "confidence": self.confidence,
            "vlm_summary": self.vlm_summary,
            "attribute_ids": list(self.attribute_ids),
            "attributes_zh": self.attributes_zh,
        }


def _annotation_from_dict(a: Dict[str, Any]) -> "AnnotationRecord":
    from drawing_review_service.parse.annotation_source import resolve_annotation_display_source

    crop_path = str(a.get("crop_path") or "")
    attribute_ids = list(a.get("attribute_ids") or [])
    class_name = str(a.get("class_name") or "")
    return AnnotationRecord(
        annotation_id=str(a.get("annotation_id") or ""),
        source=resolve_annotation_display_source(  # type: ignore[arg-type]
            row_src=str(a.get("source") or "YOLO"),
            attribute_ids=attribute_ids,
            class_name=class_name,
            crop_path=crop_path,
        ),
        class_name=class_name,
        bbox=list(a.get("bbox") or []),
        region=str(a.get("region") or ""),
        content=str(a.get("content") or ""),
        crop_path=crop_path,
        vlm_json=a.get("vlm_json"),
        confidence=float(a.get("confidence") or 0),
        vlm_summary=str(a.get("vlm_summary") or ""),
        attribute_ids=attribute_ids,
        attributes_zh=str(a.get("attributes_zh") or ""),
    )


@dataclass
class UnifiedDrawingModel:
    drawing_id: str
    image_path: str
    text_areas: TextAreaData
    annotations: List[AnnotationRecord]
    parse_artifacts: Dict[str, str] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "drawing_id": self.drawing_id,
            "image_path": self.image_path,
            "text_areas": self.text_areas.to_dict(),
            "annotations": [a.to_dict() for a in self.annotations],
            "parse_artifacts": self.parse_artifacts,
            "created_at": self.created_at,
        }

    def annotations_by_class(self, class_name: str) -> List[AnnotationRecord]:
        return [a for a in self.annotations if a.class_name == class_name]

    def annotations_for_target(self, target_id: str) -> List[AnnotationRecord]:
        from drawing_review_service.models.annotation_targets import filter_annotations_for_target

        return filter_annotations_for_target(self.annotations, target_id)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "UnifiedDrawingModel":
        ta = data.get("text_areas") or {}
        return cls(
            drawing_id=str(data.get("drawing_id") or ""),
            image_path=str(data.get("image_path") or ""),
            text_areas=TextAreaData(
                title_block=list(ta.get("title_block") or []),
                bom=list(ta.get("bom") or []),
                revisions=list(ta.get("revisions") or []),
                technical_requirements=ta.get("technical_requirements"),
                additional_block=list(ta.get("additional_block") or []),
            ),
            annotations=[
                _annotation_from_dict(a)
                for a in data.get("annotations") or []
            ],
            parse_artifacts=dict(data.get("parse_artifacts") or {}),
            created_at=str(data.get("created_at") or utc_now_iso()),
        )


@dataclass
class AuditIssue:
    field_name: str = ""
    annotation_id: str = ""
    crop_path: str = ""
    reason: str = ""
    target_area: str = ""
    field_index: int = -1
    box_page_norm: Optional[List[float]] = None
    box_regions: Optional[List[List[float]]] = None
    item_ref: str = ""

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"reason": self.reason}
        if self.field_name:
            d["field_name"] = self.field_name
        if self.annotation_id:
            d["annotation_id"] = self.annotation_id
        if self.crop_path:
            d["crop_path"] = self.crop_path
        if self.target_area:
            d["target_area"] = self.target_area
        if self.field_index >= 0:
            d["field_index"] = self.field_index
        if self.box_page_norm:
            d["box_page_norm"] = list(self.box_page_norm)
        if self.box_regions:
            d["box_regions"] = [list(b) for b in self.box_regions]
        if self.item_ref:
            d["item_ref"] = self.item_ref
        return d


@dataclass
class AuditResult:
    rule_id: str
    rule_name: str
    rule_type: str
    target: str
    severity: str
    audit_status: Literal["PASS", "FAIL", "SKIP"]
    issue_list: List[AuditIssue] = field(default_factory=list)
    item_details: List[Dict[str, str]] = field(default_factory=list)
    audit_summary: str = ""
    modification_suggestion: str = ""
    raw_response: str = ""
    elapsed_sec: float = 0.0
    batch_count: int = 1
    package_id: str = ""
    package_name: str = ""
    # model=自然语言规则模型审核；code=结构化规则可解释代码审核
    audit_engine: str = ""

    def to_dict(self) -> Dict[str, Any]:
        d = {
            "rule_id": self.rule_id,
            "rule_name": self.rule_name,
            "rule_type": self.rule_type,
            "target": self.target,
            "severity": self.severity,
            "audit_status": self.audit_status,
            "issue_list": [i.to_dict() for i in self.issue_list],
            "item_details": list(self.item_details),
            "audit_summary": self.audit_summary,
            "raw_response": self.raw_response,
            "elapsed_sec": self.elapsed_sec,
            "batch_count": self.batch_count,
            "package_id": self.package_id,
            "package_name": self.package_name,
        }
        if self.modification_suggestion:
            d["modification_suggestion"] = self.modification_suggestion
        if self.audit_engine:
            d["audit_engine"] = self.audit_engine
        return d


@dataclass
class ReviewReport:
    overall_status: Literal["PASS", "FAIL"]
    results: List[AuditResult] = field(default_factory=list)
    summary: Dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "overall_status": self.overall_status,
            "results": [r.to_dict() for r in self.results],
            "summary": self.summary,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ReviewReport":
        results = []
        for r in data.get("results") or []:
            results.append(
                AuditResult(
                    rule_id=r["rule_id"],
                    rule_name=r.get("rule_name") or r["rule_id"],
                    rule_type=r.get("rule_type") or "",
                    target=r.get("target") or "",
                    severity=r.get("severity") or "ERROR",
                    audit_status=r["audit_status"],
                    issue_list=[AuditIssue(**i) for i in r.get("issue_list") or []],
                    item_details=list(r.get("item_details") or []),
                    audit_summary=str(r.get("audit_summary") or ""),
                    modification_suggestion=str(r.get("modification_suggestion") or ""),
                    raw_response=r.get("raw_response") or "",
                    elapsed_sec=float(r.get("elapsed_sec") or 0),
                    batch_count=int(r.get("batch_count") or 1),
                    package_id=str(r.get("package_id") or ""),
                    package_name=str(r.get("package_name") or ""),
                    audit_engine=str(
                        r.get("audit_engine") or r.get("engine") or ""
                    ).strip().lower(),
                )
            )
        return cls(
            overall_status=data["overall_status"],
            results=results,
            summary=dict(data.get("summary") or {}),
        )


@dataclass
class ReviewJob:
    job_id: str
    image_path: str
    rule_ids: List[str]
    package_ids: List[str] = field(default_factory=list)
    status: JobStatus = JobStatus.PENDING
    work_dir: str = ""
    drawing: Optional[UnifiedDrawingModel] = None
    report: Optional[ReviewReport] = None
    # 重跑进行中：新结果先写入 pending_report，成功后再替换 report
    pending_rule_ids: List[str] = field(default_factory=list)
    pending_package_ids: List[str] = field(default_factory=list)
    pending_report: Optional[ReviewReport] = None
    error_message: str = ""
    source_path: str = ""
    source_filename: str = ""
    media_type: str = "image"
    page_1based: int = 1
    total_pages: int = 1
    batch_id: str = ""
    # PRT 分组：主文件 + 附属模型路径（CAD 多文件上传）
    prt_model_path: str = ""
    prt_model_paths: List[str] = field(default_factory=list)
    prt_group_id: str = ""
    task_name: str = ""
    # ui=人工上传；eval=8091 评测 Run 创建（默认不出现在 8080 历史/报告列表）
    origin: str = "ui"
    parse_status: ParseTrackState = field(default_factory=ParseTrackState)
    audit_status: AuditTrackState = field(default_factory=AuditTrackState)
    # 整图 VLM 友情提醒（旁路；不影响 overall_status / FAIL）
    friendly_reminder: FriendlyReminderState = field(default_factory=FriendlyReminderState)
    # 评测 Run 绑定的 LLM/VLM 覆盖（含 token；列表 API 勿原样外泄）
    model_profile: Optional[Dict[str, Any]] = None
    created_by_user_id: str = ""
    created_by_user_code: str = ""
    created_by_user_name: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    @classmethod
    def new(
        cls,
        image_path: str,
        rule_ids: List[str],
        work_dir: str = "",
        *,
        source_path: str = "",
        source_filename: str = "",
        media_type: str = "image",
        page_1based: int = 1,
        total_pages: int = 1,
        batch_id: str = "",
        prt_model_path: str = "",
        prt_model_paths: Optional[List[str]] = None,
        prt_group_id: str = "",
        task_name: str = "",
        package_ids: Optional[List[str]] = None,
        origin: str = "ui",
        created_by_user_id: str = "",
        created_by_user_code: str = "",
        created_by_user_name: str = "",
    ) -> "ReviewJob":
        paths = [str(p).strip() for p in (prt_model_paths or []) if str(p).strip()]
        primary = str(prt_model_path or "").strip() or (paths[0] if paths else "")
        if primary and not paths:
            paths = [primary]
        return cls(
            job_id=uuid4().hex,
            image_path=image_path,
            rule_ids=rule_ids,
            package_ids=list(package_ids or []),
            work_dir=work_dir,
            source_path=source_path or image_path,
            source_filename=source_filename or Path(image_path).name,
            media_type=media_type,
            page_1based=page_1based,
            total_pages=total_pages,
            batch_id=batch_id,
            prt_model_path=primary,
            prt_model_paths=paths,
            prt_group_id=str(prt_group_id or "").strip(),
            task_name=task_name.strip(),
            origin=str(origin or "ui").strip().lower() or "ui",
            created_by_user_id=str(created_by_user_id or "").strip(),
            created_by_user_code=str(created_by_user_code or "").strip(),
            created_by_user_name=str(created_by_user_name or "").strip(),
        )

    @property
    def display_name(self) -> str:
        if self.task_name:
            base = self.task_name
        else:
            base = self.source_filename or Path(self.image_path).name
        if self.media_type == "pdf" and self.total_pages > 1:
            return f"{base} · 第{self.page_1based}/{self.total_pages}页"
        return base

    def to_dict(self) -> Dict[str, Any]:
        return {
            "job_id": self.job_id,
            "task_name": self.task_name,
            "display_name": self.display_name,
            "image_path": self.image_path,
            "rule_ids": self.rule_ids,
            "package_ids": list(self.package_ids),
            "status": self.status.value,
            "work_dir": self.work_dir,
            "drawing": self.drawing.to_dict() if self.drawing else None,
            "report": self.report.to_dict() if self.report else None,
            "pending_rule_ids": list(self.pending_rule_ids or []),
            "pending_package_ids": list(self.pending_package_ids or []),
            "pending_report": self.pending_report.to_dict() if self.pending_report else None,
            "error_message": self.error_message,
            "source_path": self.source_path,
            "source_filename": self.source_filename,
            "media_type": self.media_type,
            "page_1based": self.page_1based,
            "total_pages": self.total_pages,
            "batch_id": self.batch_id,
            "prt_model_path": self.prt_model_path,
            "prt_model_paths": list(self.prt_model_paths or []),
            "prt_group_id": self.prt_group_id,
            "origin": self.origin or "ui",
            "parse_status": self.parse_status.to_dict(),
            "audit_status": self.audit_status.to_dict(),
            "friendly_reminder": self.friendly_reminder.to_dict(),
            "model_profile": dict(self.model_profile) if self.model_profile else None,
            "created_by_user_id": self.created_by_user_id,
            "created_by_user_code": self.created_by_user_code,
            "created_by_user_name": self.created_by_user_name,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


# 规则模型（父类 + NL / Structured）；RuleDefinition = NaturalLanguageRule 兼容旧导入
from drawing_review_service.models.rule_model import (  # noqa: E402
    REVIEW_AREA_DRAWING,
    AnyRule,
    NaturalLanguageRule,
    Rule,
    RuleCategory,
    RuleDefinition,
    StructuredRule,
    rule_from_dict,
)
