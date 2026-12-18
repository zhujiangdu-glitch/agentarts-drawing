"""字体 / 颜色库数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List
from uuid import uuid4

from drawing_review_service.models.schemas import utc_now_iso


DEFAULT_FONTS: List[str] = [
    "仿宋GB2312",
    "blockfont",
    "黑体",
    "楷体",
    "Arial",
    "Times New Roman",
]

DEFAULT_COLORS: List[str] = [
    "#000000",
    "#ff0000",
    "#0000ff",
    "#008000",
]

_LEGACY_COLOR_HEX = {
    "black": "#000000",
    "white": "#ffffff",
    "red": "#ff0000",
    "blue": "#0000ff",
    "green": "#008000",
    "yellow": "#ffff00",
}


def _new_id() -> str:
    return uuid4().hex[:12]


def _font_name_from_raw(data: Dict[str, Any]) -> str:
    return str(
        data.get("name")
        or data.get("label_zh")
        or data.get("label")
        or data.get("value")
        or ""
    ).strip()


def _color_hex_from_raw(data: Dict[str, Any]) -> str:
    raw_hex = str(data.get("hex") or data.get("color") or "").strip()
    if raw_hex:
        return raw_hex
    legacy = str(data.get("value") or "").strip().lower()
    if legacy in _LEGACY_COLOR_HEX:
        return _LEGACY_COLOR_HEX[legacy]
    return legacy


@dataclass
class FontEntry:
    entry_id: str
    name: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.entry_id,
            "name": self.name,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "FontEntry":
        return cls(
            entry_id=str(data.get("id") or _new_id()),
            name=_font_name_from_raw(data),
        )


@dataclass
class ColorEntry:
    entry_id: str
    hex: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.entry_id,
            "hex": self.hex,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ColorEntry":
        return cls(
            entry_id=str(data.get("id") or _new_id()),
            hex=_color_hex_from_raw(data),
        )


@dataclass
class StyleConfig:
    version: int = 2
    updated_at: str = field(default_factory=utc_now_iso)
    fonts: List[FontEntry] = field(default_factory=list)
    colors: List[ColorEntry] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "version": self.version,
            "updated_at": self.updated_at,
            "fonts": [f.to_dict() for f in self.fonts],
            "colors": [c.to_dict() for c in self.colors],
        }

    @classmethod
    def default(cls) -> "StyleConfig":
        fonts = [FontEntry(entry_id=_new_id(), name=name) for name in DEFAULT_FONTS]
        colors = [ColorEntry(entry_id=_new_id(), hex=hex_color) for hex_color in DEFAULT_COLORS]
        return cls(fonts=fonts, colors=colors)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "StyleConfig":
        fonts = [
            FontEntry.from_dict(item)
            for item in (data.get("fonts") or [])
            if isinstance(item, dict) and _font_name_from_raw(item)
        ]
        colors = [
            ColorEntry.from_dict(item)
            for item in (data.get("colors") or [])
            if isinstance(item, dict) and _color_hex_from_raw(item)
        ]
        return cls(
            version=int(data.get("version") or 2),
            updated_at=str(data.get("updated_at") or utc_now_iso()),
            fonts=fonts,
            colors=colors,
        )
