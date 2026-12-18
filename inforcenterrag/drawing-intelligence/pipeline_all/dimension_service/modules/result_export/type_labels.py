"""尺寸类型英文/别名 → 中文展示名（来自 dimension_types.yaml + matchers 别名）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

import yaml

_SERVICE_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = _SERVICE_ROOT / "config"
TYPES_FILE = "dimension_types.yaml"
MATCHERS_FILE = "dimension_type_matchers.yaml"

_LABEL_ZH_CACHE: Dict[str, Dict[str, str]] = {}


def _resolve_config_dir(config_dir: Optional[Path | str] = None) -> Path:
    return Path(config_dir).expanduser().resolve() if config_dir else CONFIG_DIR


def _load_yaml(path: Path) -> Dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def build_type_label_zh_map(config_dir: Optional[Path | str] = None) -> Dict[str, str]:
    """构建 type / vlm_type / cad_type / yolo_class → label_zh 查找表。"""
    base = _resolve_config_dir(config_dir)
    types_doc = _load_yaml(base / TYPES_FILE)
    matchers_doc = _load_yaml(base / MATCHERS_FILE)

    id_to_zh: Dict[str, str] = {}
    for item in types_doc.get("types") or []:
        tid = str(item.get("id") or "").strip().lower()
        if not tid:
            continue
        zh = str(item.get("label_zh") or tid).strip()
        id_to_zh[tid] = zh

    out: Dict[str, str] = dict(id_to_zh)
    for item in types_doc.get("types") or []:
        tid = str(item.get("id") or "").strip().lower()
        en = str(item.get("label_en") or "").strip().lower()
        if tid and en and tid in id_to_zh:
            out.setdefault(en, id_to_zh[tid])

    for matcher in matchers_doc.get("matchers") or []:
        type_id = str(matcher.get("type_id") or "").strip().lower()
        zh = id_to_zh.get(type_id, type_id)
        for key in matcher.get("vlm_types") or []:
            k = str(key).strip().lower()
            if k:
                out.setdefault(k, zh)
        for key in matcher.get("cad_types") or []:
            k = str(key).strip().lower()
            if k:
                out.setdefault(k, zh)
        for key in matcher.get("yolo_classes") or []:
            k = str(key).strip()
            if k:
                out.setdefault(k, zh)

    out.setdefault("other", id_to_zh.get("unclassified", "未分类"))
    return out


def get_type_label_zh_map(config_dir: Optional[Path | str] = None) -> Dict[str, str]:
    key = str(_resolve_config_dir(config_dir))
    if key not in _LABEL_ZH_CACHE:
        _LABEL_ZH_CACHE[key] = build_type_label_zh_map(config_dir)
    return _LABEL_ZH_CACHE[key]


def lookup_type_label_zh(
    type_key: str,
    *,
    config_dir: Optional[Path | str] = None,
) -> str:
    """按 type 别名查中文名；未命中返回空串。"""
    key = str(type_key or "").strip()
    if not key:
        return ""
    label_map = get_type_label_zh_map(config_dir)
    if key in label_map:
        return label_map[key]
    lower = key.lower()
    if lower in label_map:
        return label_map[lower]
    return ""
