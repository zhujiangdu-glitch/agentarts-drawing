"""字体 / 颜色库配置管理。

双层：
- ``config.builtin.json``：出厂种子（入库）
- ``_local/config.json``：本机增删改（不入库）

API 仍返回合并后的 fonts/colors；写操作只落 ``_local``。
"""

from __future__ import annotations

import json
import logging
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from drawing_review_service.config.loader import ReviewServiceConfig
from drawing_review_service.models.schemas import utc_now_iso
from config_schema_service.style_config.models import ColorEntry, FontEntry, StyleConfig, _new_id

logger = logging.getLogger(__name__)

_HEX_RE = re.compile(r"^#?[0-9a-fA-F]{6}$")
_RGB_RE = re.compile(
    r"^\s*r\s*=\s*(\d+)\s*,\s*g\s*=\s*(\d+)\s*,\s*b\s*=\s*(\d+)\s*$",
    flags=re.IGNORECASE,
)


def parse_color_input(value: Optional[str]) -> str:
    """解析 hex 或 r=,g=,b= 输入，返回小写 #rrggbb。"""
    s = str(value or "").strip()
    if not s:
        raise ValueError("颜色不能为空")

    rgb = _RGB_RE.match(s)
    if rgb:
        r, g, b = int(rgb.group(1)), int(rgb.group(2)), int(rgb.group(3))
        for channel in (r, g, b):
            if channel < 0 or channel > 255:
                raise ValueError("RGB 分量须在 0–255 之间")
        return f"#{r:02x}{g:02x}{b:02x}"

    lower = s.lower()
    if lower.startswith("#"):
        candidate = lower
    elif _HEX_RE.match(lower):
        candidate = f"#{lower}"
    else:
        raise ValueError("颜色格式无效，请使用 #RRGGBB 或 r=255,g=0,b=0")

    if not _HEX_RE.match(candidate):
        raise ValueError("颜色 hex 格式无效，应为 #RRGGBB")
    return candidate


def _empty_local() -> Dict[str, Any]:
    return {
        "version": 2,
        "updated_at": "",
        "fonts": [],
        "colors": [],
        "hidden_font_ids": [],
        "hidden_color_ids": [],
    }


class StyleConfigManager:
    def __init__(self, cfg: ReviewServiceConfig) -> None:
        self.cfg = cfg
        self.config_dir = cfg.style_config_dir
        self.builtin_path = self.config_dir / "config.builtin.json"
        self.local_dir = self.config_dir / "_local"
        self.local_path = self.local_dir / "config.json"
        self.legacy_path = self.config_dir / "config.json"
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self.local_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._migrate_legacy_once()

    def _read_json(self, path: Path) -> Dict[str, Any]:
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception as e:
            logger.warning("读取样式配置失败 %s: %s", path, e)
            return {}

    def _load_builtin(self) -> StyleConfig:
        data = self._read_json(self.builtin_path)
        if data:
            return StyleConfig.from_dict(data)
        return StyleConfig.default()

    def _load_local_raw(self) -> Dict[str, Any]:
        data = self._read_json(self.local_path)
        if not data:
            return _empty_local()
        out = _empty_local()
        out["updated_at"] = str(data.get("updated_at") or "")
        out["fonts"] = [x for x in (data.get("fonts") or []) if isinstance(x, dict)]
        out["colors"] = [x for x in (data.get("colors") or []) if isinstance(x, dict)]
        out["hidden_font_ids"] = [
            str(x).strip() for x in (data.get("hidden_font_ids") or []) if str(x).strip()
        ]
        out["hidden_color_ids"] = [
            str(x).strip() for x in (data.get("hidden_color_ids") or []) if str(x).strip()
        ]
        return out

    def _save_local_raw(self, raw: Dict[str, Any]) -> None:
        raw = dict(raw)
        raw["version"] = 2
        raw["updated_at"] = utc_now_iso()
        self.local_path.parent.mkdir(parents=True, exist_ok=True)
        self.local_path.write_text(
            json.dumps(raw, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _migrate_legacy_once(self) -> None:
        """旧 ``config.json`` → ``_local``（仅补本机增量，不改出厂文件）。"""
        if self.local_path.is_file() or not self.legacy_path.is_file():
            return
        legacy = self._read_json(self.legacy_path)
        if not legacy:
            return
        builtin = self._load_builtin()
        b_font_ids = {f.entry_id for f in builtin.fonts}
        b_font_names = {f.name.strip().casefold() for f in builtin.fonts}
        b_color_ids = {c.entry_id for c in builtin.colors}
        b_color_hex = {c.hex.strip().lower() for c in builtin.colors}
        local = _empty_local()
        for item in legacy.get("fonts") or []:
            if not isinstance(item, dict):
                continue
            fe = FontEntry.from_dict(item)
            if not fe.name:
                continue
            if fe.entry_id in b_font_ids:
                # 同 id：若改名则记为 override
                match = next((x for x in builtin.fonts if x.entry_id == fe.entry_id), None)
                if match and match.name != fe.name:
                    local["fonts"].append(fe.to_dict())
                continue
            if fe.name.strip().casefold() in b_font_names:
                continue
            local["fonts"].append(fe.to_dict())
        for item in legacy.get("colors") or []:
            if not isinstance(item, dict):
                continue
            ce = ColorEntry.from_dict(item)
            if not ce.hex:
                continue
            if ce.entry_id in b_color_ids:
                match = next((x for x in builtin.colors if x.entry_id == ce.entry_id), None)
                if match and match.hex.lower() != ce.hex.lower():
                    local["colors"].append(ce.to_dict())
                continue
            if ce.hex.strip().lower() in b_color_hex:
                continue
            local["colors"].append(ce.to_dict())
        if local["fonts"] or local["colors"]:
            self._save_local_raw(local)
            logger.info("已迁移旧 style config.json 增量到 _local/")

    def _merge(self, builtin: StyleConfig, local: Dict[str, Any]) -> StyleConfig:
        hidden_f: Set[str] = set(local.get("hidden_font_ids") or [])
        hidden_c: Set[str] = set(local.get("hidden_color_ids") or [])
        overrides_f = {
            FontEntry.from_dict(x).entry_id: FontEntry.from_dict(x)
            for x in (local.get("fonts") or [])
            if isinstance(x, dict) and FontEntry.from_dict(x).name
        }
        overrides_c = {
            ColorEntry.from_dict(x).entry_id: ColorEntry.from_dict(x)
            for x in (local.get("colors") or [])
            if isinstance(x, dict) and ColorEntry.from_dict(x).hex
        }
        builtin_f_ids = {f.entry_id for f in builtin.fonts}
        builtin_c_ids = {c.entry_id for c in builtin.colors}

        fonts: List[FontEntry] = []
        for f in builtin.fonts:
            if f.entry_id in hidden_f:
                continue
            fonts.append(overrides_f.get(f.entry_id, f))
        for eid, f in overrides_f.items():
            if eid not in builtin_f_ids and eid not in hidden_f:
                fonts.append(f)

        colors: List[ColorEntry] = []
        for c in builtin.colors:
            if c.entry_id in hidden_c:
                continue
            colors.append(overrides_c.get(c.entry_id, c))
        for eid, c in overrides_c.items():
            if eid not in builtin_c_ids and eid not in hidden_c:
                colors.append(c)

        return StyleConfig(
            version=2,
            updated_at=str(local.get("updated_at") or builtin.updated_at or utc_now_iso()),
            fonts=fonts,
            colors=colors,
        )

    def _load(self) -> StyleConfig:
        return self._merge(self._load_builtin(), self._load_local_raw())

    def _builtin_font_ids(self) -> Set[str]:
        return {f.entry_id for f in self._load_builtin().fonts}

    def _builtin_color_ids(self) -> Set[str]:
        return {c.entry_id for c in self._load_builtin().colors}

    def _payload_from_config(self, config: StyleConfig) -> Dict[str, Any]:
        return config.to_dict()

    def api_payload(self) -> Dict[str, Any]:
        with self._lock:
            return self._payload_from_config(self._load())

    @staticmethod
    def _find_font(config: StyleConfig, entry_id: str) -> FontEntry:
        for item in config.fonts:
            if item.entry_id == entry_id:
                return item
        raise KeyError("字体不存在")

    @staticmethod
    def _find_color(config: StyleConfig, entry_id: str) -> ColorEntry:
        for item in config.colors:
            if item.entry_id == entry_id:
                return item
        raise KeyError("颜色不存在")

    @staticmethod
    def _font_name_taken(config: StyleConfig, name: str, *, exclude_id: str = "") -> bool:
        key = name.strip().casefold()
        return any(
            f.name.strip().casefold() == key and f.entry_id != exclude_id for f in config.fonts
        )

    @staticmethod
    def _color_hex_taken(config: StyleConfig, hex_color: str, *, exclude_id: str = "") -> bool:
        key = hex_color.strip().lower()
        return any(
            c.hex.strip().lower() == key and c.entry_id != exclude_id for c in config.colors
        )

    def add_font(self, *, name: str) -> Dict[str, Any]:
        font_name = str(name or "").strip()
        if not font_name:
            raise ValueError("字体名称不能为空")
        with self._lock:
            config = self._load()
            if self._font_name_taken(config, font_name):
                raise ValueError(f"字体已存在: {font_name}")
            local = self._load_local_raw()
            entry = FontEntry(entry_id=_new_id(), name=font_name)
            local["fonts"].append(entry.to_dict())
            self._save_local_raw(local)
            return self._payload_from_config(self._load())

    def update_font(self, entry_id: str, *, name: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            config = self._load()
            item = self._find_font(config, entry_id)
            if name is not None:
                font_name = str(name).strip()
                if not font_name:
                    raise ValueError("字体名称不能为空")
                if self._font_name_taken(config, font_name, exclude_id=entry_id):
                    raise ValueError(f"字体已存在: {font_name}")
                item.name = font_name
            local = self._load_local_raw()
            fonts = [FontEntry.from_dict(x) for x in local.get("fonts") or [] if isinstance(x, dict)]
            found = False
            for i, f in enumerate(fonts):
                if f.entry_id == entry_id:
                    fonts[i] = FontEntry(entry_id=entry_id, name=item.name)
                    found = True
                    break
            if not found:
                fonts.append(FontEntry(entry_id=entry_id, name=item.name))
            local["fonts"] = [f.to_dict() for f in fonts if f.name]
            self._save_local_raw(local)
            return self._payload_from_config(self._load())

    def remove_font(self, entry_id: str) -> Dict[str, Any]:
        with self._lock:
            config = self._load()
            self._find_font(config, entry_id)  # ensure exists
            local = self._load_local_raw()
            if entry_id in self._builtin_font_ids():
                if entry_id not in local["hidden_font_ids"]:
                    local["hidden_font_ids"].append(entry_id)
                local["fonts"] = [
                    x for x in (local.get("fonts") or [])
                    if not (isinstance(x, dict) and str(x.get("id") or "") == entry_id)
                ]
            else:
                local["fonts"] = [
                    x for x in (local.get("fonts") or [])
                    if not (isinstance(x, dict) and str(x.get("id") or "") == entry_id)
                ]
            self._save_local_raw(local)
            return self._payload_from_config(self._load())

    def add_color(self, *, color: str) -> Dict[str, Any]:
        hex_color = parse_color_input(color)
        with self._lock:
            config = self._load()
            if self._color_hex_taken(config, hex_color):
                raise ValueError(f"颜色已存在: {hex_color}")
            local = self._load_local_raw()
            entry = ColorEntry(entry_id=_new_id(), hex=hex_color)
            local["colors"].append(entry.to_dict())
            self._save_local_raw(local)
            return self._payload_from_config(self._load())

    def update_color(self, entry_id: str, *, color: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            config = self._load()
            item = self._find_color(config, entry_id)
            if color is not None:
                hex_color = parse_color_input(color)
                if self._color_hex_taken(config, hex_color, exclude_id=entry_id):
                    raise ValueError(f"颜色已存在: {hex_color}")
                item.hex = hex_color
            local = self._load_local_raw()
            colors = [ColorEntry.from_dict(x) for x in local.get("colors") or [] if isinstance(x, dict)]
            found = False
            for i, c in enumerate(colors):
                if c.entry_id == entry_id:
                    colors[i] = ColorEntry(entry_id=entry_id, hex=item.hex)
                    found = True
                    break
            if not found:
                colors.append(ColorEntry(entry_id=entry_id, hex=item.hex))
            local["colors"] = [c.to_dict() for c in colors if c.hex]
            self._save_local_raw(local)
            return self._payload_from_config(self._load())

    def remove_color(self, entry_id: str) -> Dict[str, Any]:
        with self._lock:
            config = self._load()
            self._find_color(config, entry_id)
            local = self._load_local_raw()
            if entry_id in self._builtin_color_ids():
                if entry_id not in local["hidden_color_ids"]:
                    local["hidden_color_ids"].append(entry_id)
                local["colors"] = [
                    x for x in (local.get("colors") or [])
                    if not (isinstance(x, dict) and str(x.get("id") or "") == entry_id)
                ]
            else:
                local["colors"] = [
                    x for x in (local.get("colors") or [])
                    if not (isinstance(x, dict) and str(x.get("id") or "") == entry_id)
                ]
            self._save_local_raw(local)
            return self._payload_from_config(self._load())
