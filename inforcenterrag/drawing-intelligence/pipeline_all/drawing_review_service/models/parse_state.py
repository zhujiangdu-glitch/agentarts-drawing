"""解析状态与任务命名等扩展字段。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List

ParseTrackStatus = str  # pending | running | done | failed | skipped


def _as_sec(value: Any) -> float:
    try:
        n = float(value or 0)
    except (TypeError, ValueError):
        return 0.0
    return round(max(0.0, n), 2)


def iso_elapsed_sec(started_at: str) -> float:
    """UTC ISO 起点 → 至今秒数；非法则 0。"""
    raw = str(started_at or "").strip()
    if not raw:
        return 0.0
    try:
        t0 = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if t0.tzinfo is None:
            t0 = t0.replace(tzinfo=timezone.utc)
        return _as_sec((datetime.now(timezone.utc) - t0.astimezone(timezone.utc)).total_seconds())
    except Exception:
        return 0.0


@dataclass
class FriendlyReminderItem:
    """整图 VLM「友情提醒」观察项（默认不算 FAIL）。"""

    summary: str
    location_hint: str = ""
    category: str = "observation"  # residual_line | hand_slip | observation | other

    def to_dict(self) -> Dict[str, Any]:
        return {
            "summary": self.summary,
            "location_hint": self.location_hint,
            "category": self.category,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any] | None) -> "FriendlyReminderItem":
        if not data:
            return cls(summary="")
        return cls(
            summary=str(data.get("summary") or "").strip(),
            location_hint=str(data.get("location_hint") or "").strip(),
            category=str(data.get("category") or "observation").strip() or "observation",
        )


@dataclass
class FriendlyReminderState:
    """旁路整图提醒：pending|running|done|failed|skipped。"""

    status: ParseTrackStatus = "skipped"
    error: str = ""
    items: List[FriendlyReminderItem] = field(default_factory=list)
    elapsed_sec: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "error": self.error,
            "items": [it.to_dict() for it in self.items],
            "elapsed_sec": float(self.elapsed_sec or 0.0),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any] | None) -> "FriendlyReminderState":
        if not data:
            return cls()
        items_raw = data.get("items") or []
        items: List[FriendlyReminderItem] = []
        if isinstance(items_raw, list):
            for raw in items_raw:
                if isinstance(raw, dict):
                    it = FriendlyReminderItem.from_dict(raw)
                    if it.summary:
                        items.append(it)
        return cls(
            status=str(data.get("status") or "skipped"),
            error=str(data.get("error") or ""),
            items=items,
            elapsed_sec=float(data.get("elapsed_sec") or 0.0),
        )

    def is_running(self) -> bool:
        return self.status in ("pending", "running")


@dataclass
class ParseTrackState:
    text: ParseTrackStatus = "pending"
    annotations: ParseTrackStatus = "pending"
    text_error: str = ""
    annotations_error: str = ""
    text_elapsed_sec: float = 0.0
    annotations_elapsed_sec: float = 0.0
    text_cad_elapsed_sec: float = 0.0
    annotations_cad_elapsed_sec: float = 0.0
    text_started_at: str = ""
    annotations_started_at: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "text": self.text,
            "annotations": self.annotations,
            "text_error": self.text_error,
            "annotations_error": self.annotations_error,
            "text_elapsed_sec": _as_sec(self.text_elapsed_sec),
            "annotations_elapsed_sec": _as_sec(self.annotations_elapsed_sec),
            "text_cad_elapsed_sec": _as_sec(self.text_cad_elapsed_sec),
            "annotations_cad_elapsed_sec": _as_sec(self.annotations_cad_elapsed_sec),
            "text_started_at": self.text_started_at or "",
            "annotations_started_at": self.annotations_started_at or "",
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any] | None) -> "ParseTrackState":
        if not data:
            return cls()
        return cls(
            text=str(data.get("text") or "pending"),
            annotations=str(data.get("annotations") or "pending"),
            text_error=str(data.get("text_error") or ""),
            annotations_error=str(data.get("annotations_error") or ""),
            text_elapsed_sec=_as_sec(data.get("text_elapsed_sec")),
            annotations_elapsed_sec=_as_sec(data.get("annotations_elapsed_sec")),
            text_cad_elapsed_sec=_as_sec(data.get("text_cad_elapsed_sec")),
            annotations_cad_elapsed_sec=_as_sec(data.get("annotations_cad_elapsed_sec")),
            text_started_at=str(data.get("text_started_at") or ""),
            annotations_started_at=str(data.get("annotations_started_at") or ""),
        )

    def is_background_running(self) -> bool:
        return self.text == "running" or self.annotations == "running"


@dataclass
class AuditTrackState:
    """分轨审核状态（与解析轨独立；文本审完可先出 findings，不必等标注审）。"""

    text: ParseTrackStatus = "skipped"
    annotations: ParseTrackStatus = "skipped"
    text_error: str = ""
    annotations_error: str = ""
    text_elapsed_sec: float = 0.0
    annotations_elapsed_sec: float = 0.0
    text_started_at: str = ""
    annotations_started_at: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "text": self.text,
            "annotations": self.annotations,
            "text_error": self.text_error,
            "annotations_error": self.annotations_error,
            "text_elapsed_sec": _as_sec(self.text_elapsed_sec),
            "annotations_elapsed_sec": _as_sec(self.annotations_elapsed_sec),
            "text_started_at": self.text_started_at or "",
            "annotations_started_at": self.annotations_started_at or "",
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any] | None) -> "AuditTrackState":
        if not data:
            return cls()
        return cls(
            text=str(data.get("text") or "skipped"),
            annotations=str(data.get("annotations") or "skipped"),
            text_error=str(data.get("text_error") or ""),
            annotations_error=str(data.get("annotations_error") or ""),
            text_elapsed_sec=_as_sec(data.get("text_elapsed_sec")),
            annotations_elapsed_sec=_as_sec(data.get("annotations_elapsed_sec")),
            text_started_at=str(data.get("text_started_at") or ""),
            annotations_started_at=str(data.get("annotations_started_at") or ""),
        )

    def settled(self, track: str) -> bool:
        st = self.text if track == "text" else self.annotations
        return st in ("done", "failed", "skipped")
