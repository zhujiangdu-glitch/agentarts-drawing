"""文本区域数据结构与标签常量（跨服务共享）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

TEXT_AREA_TARGETS = frozenset(
    {
        "title_block",
        "bom",
        "revisions",
        "technical_requirements",
        "additional_block",
    }
)

TEXT_AREA_LABELS: Dict[str, str] = {
    "title_block": "标题栏",
    "bom": "明细栏",
    "revisions": "变更栏",
    "technical_requirements": "技术要求",
    "additional_block": "附加栏",
}


@dataclass
class TextAreaData:
    title_block: List[Dict[str, Any]] = field(default_factory=list)
    bom: List[Dict[str, Any]] = field(default_factory=list)
    revisions: List[Dict[str, Any]] = field(default_factory=list)
    technical_requirements: Optional[List[Any]] = None
    additional_block: List[Dict[str, Any]] = field(default_factory=list)

    def get_area(self, area: str) -> Any:
        if area == "title_block":
            return self.title_block
        if area == "bom":
            return self.bom
        if area == "revisions":
            return self.revisions
        if area == "technical_requirements":
            return self.technical_requirements
        if area == "additional_block":
            return self.additional_block
        raise KeyError(area)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "title_block": self.title_block,
            "bom": self.bom,
            "revisions": self.revisions,
            "technical_requirements": self.technical_requirements,
            "additional_block": self.additional_block,
        }
