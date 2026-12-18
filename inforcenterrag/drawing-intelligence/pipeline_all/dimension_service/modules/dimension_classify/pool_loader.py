# -*- coding: utf-8 -*-
"""从 dimension_types.yaml + dimension_type_matchers.yaml 组装分类属性池。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import yaml

_SERVICE_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = _SERVICE_ROOT / "config"
TYPES_FILE = "dimension_types.yaml"
MATCHERS_FILE = "dimension_type_matchers.yaml"

_COMPILED_OCR: Dict[str, List[re.Pattern]] = {}


@dataclass(frozen=True)
class OcrSuppressIf:
    """OCR 规则生效前的互斥条件（任一满足则跳过该类型的 ocr_regex）。"""

    vlm_types: tuple[str, ...] = ()
    cad_types: tuple[str, ...] = ()
    yolo_classes: tuple[str, ...] = ()
    matched_type_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class AttributeDef:
    id: str
    label_zh: str
    label_en: str
    match_rules: str
    yolo_classes: tuple[str, ...] = ()
    vlm_types: tuple[str, ...] = ()
    cad_types: tuple[str, ...] = ()
    ocr_regex: tuple[str, ...] = ()
    vlm_nonempty_fields: tuple[str, ...] = ()
    cad_nonempty_fields: tuple[str, ...] = ()
    vlm_prefix_regex: tuple[str, ...] = ()
    match_sources: tuple[str, ...] = ()
    fallback_only: bool = False
    ocr_suppress_if: Optional[OcrSuppressIf] = None


def _load_yaml(path: Path) -> Dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _compile_patterns(attr_id: str, patterns: Sequence[str]) -> List[re.Pattern]:
    out: List[re.Pattern] = []
    for pat in patterns:
        if not pat:
            continue
        try:
            out.append(re.compile(pat, re.IGNORECASE | re.UNICODE))
        except re.error as e:
            raise ValueError(f"类型 {attr_id} 的 ocr_regex 无效: {pat!r}") from e
    return out


def _resolve_config_dir(config_dir: Optional[Path | str] = None) -> Path:
    return Path(config_dir).expanduser().resolve() if config_dir else CONFIG_DIR


def _parse_ocr_suppress_if(raw: Any) -> Optional[OcrSuppressIf]:
    if not isinstance(raw, dict):
        return None
    vlm_types = tuple(
        str(x).strip().lower() for x in (raw.get("vlm_types") or []) if str(x).strip()
    )
    cad_types = tuple(
        str(x).strip().lower() for x in (raw.get("cad_types") or []) if str(x).strip()
    )
    yolo_classes = tuple(
        str(x).strip().lower() for x in (raw.get("yolo_classes") or []) if str(x).strip()
    )
    matched_type_ids = tuple(
        str(x).strip() for x in (raw.get("matched_type_ids") or []) if str(x).strip()
    )
    if not vlm_types and not cad_types and not yolo_classes and not matched_type_ids:
        return None
    return OcrSuppressIf(
        vlm_types=vlm_types,
        cad_types=cad_types,
        yolo_classes=yolo_classes,
        matched_type_ids=matched_type_ids,
    )


def load_classify_pool(config_dir: Optional[Path | str] = None) -> List[AttributeDef]:
    """加载分类属性池（types 标签 + matchers 规则）。"""
    base = _resolve_config_dir(config_dir)
    types_doc = _load_yaml(base / TYPES_FILE)
    matchers_doc = _load_yaml(base / MATCHERS_FILE)
    matchers_by_id = {
        str(m.get("type_id") or ""): m for m in (matchers_doc.get("matchers") or [])
    }

    pool: List[AttributeDef] = []
    for item in types_doc.get("types") or []:
        tid = str(item.get("id") or "").strip()
        if not tid:
            continue
        matcher = matchers_by_id.get(tid) or {}
        pool.append(
            AttributeDef(
                id=tid,
                label_zh=str(item.get("label_zh") or tid),
                label_en=str(item.get("label_en") or tid),
                match_rules=str(matcher.get("match_rules") or "").strip(),
                yolo_classes=tuple(
                    str(x).lower() for x in (matcher.get("yolo_classes") or [])
                ),
                vlm_types=tuple(
                    str(x).lower() for x in (matcher.get("vlm_types") or [])
                ),
                cad_types=tuple(
                    str(x).lower() for x in (matcher.get("cad_types") or [])
                ),
                ocr_regex=tuple(matcher.get("ocr_regex") or []),
                vlm_nonempty_fields=tuple(matcher.get("vlm_nonempty_fields") or []),
                cad_nonempty_fields=tuple(matcher.get("cad_nonempty_fields") or []),
                vlm_prefix_regex=tuple(matcher.get("vlm_prefix_regex") or []),
                match_sources=tuple(
                    str(x).strip().upper()
                    for x in (matcher.get("match_sources") or [])
                ),
                fallback_only=bool(matcher.get("fallback_only")),
                ocr_suppress_if=_parse_ocr_suppress_if(matcher.get("ocr_suppress_if")),
            )
        )

    _COMPILED_OCR.clear()
    for attr in pool:
        if attr.ocr_regex:
            _COMPILED_OCR[attr.id] = _compile_patterns(attr.id, attr.ocr_regex)
    return pool


def load_type_catalog(config_dir: Optional[Path | str] = None) -> List[Dict[str, str]]:
    """返回类型 id / 中英文标签列表（供 UI 筛选项）。"""
    base = _resolve_config_dir(config_dir)
    types_doc = _load_yaml(base / TYPES_FILE)
    rows: List[Dict[str, str]] = []
    for item in types_doc.get("types") or []:
        tid = str(item.get("id") or "").strip()
        if not tid:
            continue
        rows.append(
            {
                "id": tid,
                "label_zh": str(item.get("label_zh") or tid),
                "label_en": str(item.get("label_en") or tid),
            }
        )
    return rows


def get_compiled_ocr_patterns() -> Dict[str, List[re.Pattern]]:
    return _COMPILED_OCR


def default_config_dir() -> Path:
    return CONFIG_DIR
