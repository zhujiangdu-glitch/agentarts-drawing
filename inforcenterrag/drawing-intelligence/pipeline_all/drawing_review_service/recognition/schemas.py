"""识图任务数据模型（仅存 recognize_jobs/，不入审图列表）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class RecognitionStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class TrackStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"


VALID_TRACKS = frozenset({"text", "annotation"})


class RecognitionBatchStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    PARTIAL = "partial"  # 部分子任务成功、部分失败
    FAILED = "failed"


@dataclass
class RecognitionJob:
    recognition_id: str
    status: RecognitionStatus = RecognitionStatus.PENDING
    source_filename: str = ""
    media_type: str = "image"
    source_path: str = ""
    image_path: str = ""
    page_1based: int = 1
    total_pages: int = 1
    pages_spec: str = "1"
    requested_tracks: List[str] = field(default_factory=lambda: ["text", "annotation"])
    tracks: Dict[str, str] = field(default_factory=dict)
    track_errors: Dict[str, str] = field(default_factory=dict)
    prt_model_path: str = ""
    prt_model_paths: List[str] = field(default_factory=list)
    prt_group_id: str = ""
    batch_id: str = ""
    error_message: str = ""
    created_at: str = ""
    view_url: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "recognition_id": self.recognition_id,
            "status": self.status.value,
            "source_filename": self.source_filename,
            "media_type": self.media_type,
            "source_path": self.source_path,
            "image_path": self.image_path,
            "page_1based": self.page_1based,
            "total_pages": self.total_pages,
            "pages_spec": self.pages_spec,
            "requested_tracks": list(self.requested_tracks),
            "tracks": dict(self.tracks),
            "track_errors": dict(self.track_errors),
            "prt_model_path": self.prt_model_path,
            "prt_model_paths": list(self.prt_model_paths),
            "prt_group_id": self.prt_group_id,
            "batch_id": self.batch_id,
            "error_message": self.error_message,
            "created_at": self.created_at,
            "view_url": self.view_url or f"/recognize_agent/{self.recognition_id}/",
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> RecognitionJob:
        st = str(data.get("status") or "pending").lower()
        try:
            status = RecognitionStatus(st)
        except ValueError:
            status = RecognitionStatus.PENDING
        req = [str(t) for t in (data.get("requested_tracks") or ["text", "annotation"]) if str(t) in VALID_TRACKS]
        if not req:
            req = ["text", "annotation"]
        return cls(
            recognition_id=str(data.get("recognition_id") or ""),
            status=status,
            source_filename=str(data.get("source_filename") or ""),
            media_type=str(data.get("media_type") or "image"),
            source_path=str(data.get("source_path") or ""),
            image_path=str(data.get("image_path") or ""),
            page_1based=int(data.get("page_1based") or 1),
            total_pages=int(data.get("total_pages") or 1),
            pages_spec=str(data.get("pages_spec") or "1"),
            requested_tracks=req,
            tracks={str(k): str(v) for k, v in (data.get("tracks") or {}).items()},
            track_errors={str(k): str(v) for k, v in (data.get("track_errors") or {}).items()},
            prt_model_path=str(data.get("prt_model_path") or ""),
            prt_model_paths=[str(p) for p in (data.get("prt_model_paths") or []) if str(p).strip()],
            prt_group_id=str(data.get("prt_group_id") or ""),
            batch_id=str(data.get("batch_id") or ""),
            error_message=str(data.get("error_message") or ""),
            created_at=str(data.get("created_at") or ""),
            view_url=str(data.get("view_url") or ""),
        )


@dataclass
class RecognitionBatch:
    """薄编排容器：聚合多个 RecognitionJob，不改动 worker。"""

    batch_id: str
    status: RecognitionBatchStatus = RecognitionBatchStatus.PENDING
    recognition_ids: List[str] = field(default_factory=list)
    items: List[Dict[str, Any]] = field(default_factory=list)
    requested_tracks: List[str] = field(default_factory=lambda: ["text", "annotation"])
    batch_upload_id: str = ""
    created_at: str = ""
    updated_at: str = ""
    error_message: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "status": self.status.value,
            "recognition_ids": list(self.recognition_ids),
            "items": [dict(x) for x in self.items],
            "requested_tracks": list(self.requested_tracks),
            "batch_upload_id": self.batch_upload_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "error_message": self.error_message,
            "job_count": len(self.items),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> RecognitionBatch:
        st = str(data.get("status") or "pending").lower()
        try:
            status = RecognitionBatchStatus(st)
        except ValueError:
            status = RecognitionBatchStatus.PENDING
        req = [
            str(t)
            for t in (data.get("requested_tracks") or ["text", "annotation"])
            if str(t) in VALID_TRACKS
        ]
        if not req:
            req = ["text", "annotation"]
        items = [dict(x) for x in (data.get("items") or []) if isinstance(x, dict)]
        ids = [str(x) for x in (data.get("recognition_ids") or []) if str(x).strip()]
        if not ids:
            ids = [str(it.get("recognition_id") or "") for it in items if str(it.get("recognition_id") or "")]
        return cls(
            batch_id=str(data.get("batch_id") or ""),
            status=status,
            recognition_ids=ids,
            items=items,
            requested_tracks=req,
            batch_upload_id=str(data.get("batch_upload_id") or ""),
            created_at=str(data.get("created_at") or ""),
            updated_at=str(data.get("updated_at") or ""),
            error_message=str(data.get("error_message") or ""),
        )


def aggregate_batch_status(item_statuses: List[str]) -> RecognitionBatchStatus:
    """根据子任务状态汇总 batch 顶层状态。"""
    if not item_statuses:
        return RecognitionBatchStatus.FAILED
    norms = [str(s or "").lower() for s in item_statuses]
    create_fail = "create_failed"
    terminal_ok = {RecognitionStatus.COMPLETED.value}
    terminal_bad = {RecognitionStatus.FAILED.value, create_fail}
    pending_like = {
        RecognitionStatus.PENDING.value,
        RecognitionStatus.RUNNING.value,
        "",
    }
    n = len(norms)
    n_ok = sum(1 for s in norms if s in terminal_ok)
    n_bad = sum(1 for s in norms if s in terminal_bad)
    n_running = sum(1 for s in norms if s == RecognitionStatus.RUNNING.value)
    n_open = sum(1 for s in norms if s in pending_like or s not in terminal_ok | terminal_bad)
    if n_open:
        # 任一子任务已启动/已有终态混未完成 → running；全还在排队 → pending
        if n_running or n_ok or n_bad:
            return RecognitionBatchStatus.RUNNING
        return RecognitionBatchStatus.PENDING
    if n_ok == n:
        return RecognitionBatchStatus.COMPLETED
    if n_bad == n:
        return RecognitionBatchStatus.FAILED
    return RecognitionBatchStatus.PARTIAL
