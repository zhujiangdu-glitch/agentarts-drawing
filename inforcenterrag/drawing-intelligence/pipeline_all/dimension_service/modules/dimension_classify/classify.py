# -*- coding: utf-8 -*-
"""工程图尺寸标注多属性分类（dimension_types + dimension_type_matchers）。"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from .pool_loader import (
    CONFIG_DIR,
    AttributeDef,
    OcrSuppressIf,
    default_config_dir,
    get_compiled_ocr_patterns,
    load_classify_pool,
    load_type_catalog,
)
from .text_utils import peel_trailing_note_for_match

logger = logging.getLogger(__name__)

_ATTR_SEP = ";"
_UNCLASSIFIED_ID = "unclassified"
_CAD_STRUCT_FIELDS = (
    "raw_text",
    "prefix",
    "base_value",
    "fit_code",
    "upper_val",
    "lower_val",
    "full_description",
    "value",
    "name",
    "scale",
    "letter",
    "direction",
    "ratio",
    "feature",
    "tolerance",
    "datum",
    "parameter_type",
    "numeric_value",
    "texture_direction",
)


def normalize_dimension_text(text: str) -> str:
    """统一 OCR 中常见的直径/球直径与括号写法，便于规则匹配。"""
    s = (text or "").strip()
    s = s.replace("（", "(").replace("）", ")")
    s = s.replace("\\Phi", "Φ")
    for old in ("∅", "⌀", "φ", "Ø", "ø"):
        s = s.replace(old, "Φ")
    s = re.sub(r"S\s*Φ", "SΦ", s, flags=re.IGNORECASE)
    return s


def _parse_vlm_object(content: str) -> Optional[Dict[str, Any]]:
    if not content or not str(content).strip().startswith("{"):
        return None
    try:
        obj = json.loads(content)
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) else None


def _vlm_field_nonempty(obj: Dict[str, Any], key: str) -> bool:
    val = obj.get(key)
    if val is None:
        return False
    return bool(str(val).strip())


def _cad_field_nonempty(obj: Optional[Dict[str, Any]], key: str) -> bool:
    if not obj:
        return False
    return _vlm_field_nonempty(obj, key)


def _extract_cad_type(row: Dict[str, Any]) -> str:
    cad_type = str(row.get("type") or row.get("cad_type") or "").strip().lower()
    if cad_type in {"unknown", "unk", "none"}:
        return ""
    return cad_type


def _build_cad_fields(row: Dict[str, Any], *, content: str) -> Optional[Dict[str, Any]]:
    cad_fields: Dict[str, Any] = {}
    for key in _CAD_STRUCT_FIELDS:
        val = row.get(key)
        if val not in (None, ""):
            cad_fields[key] = val
    if not cad_fields.get("raw_text") and content:
        cad_fields["raw_text"] = content
    return cad_fields or None


def _vlm_prefix_match(obj: Dict[str, Any], patterns: Sequence[str]) -> bool:
    prefix = normalize_dimension_text(str(obj.get("prefix") or ""))
    if not prefix:
        return False
    for pat in patterns:
        if pat and re.search(pat, prefix, re.IGNORECASE | re.UNICODE):
            return True
    return False


def _ocr_regex_match(attr_id: str, text: str) -> bool:
    patterns = get_compiled_ocr_patterns().get(attr_id)
    if not patterns:
        return False
    return any(p.search(text) for p in patterns)


@dataclass
class RowMatchContext:
    source: str  # YOLO | OCR | CAD
    class_name: str = ""
    content: str = ""
    normalized_text: str = ""
    vlm: Optional[Dict[str, Any]] = None
    vlm_type: str = ""
    cad_type: str = ""
    cad_fields: Optional[Dict[str, Any]] = None


def build_match_context(row: Dict[str, Any]) -> RowMatchContext:
    source = str(row.get("source") or "").strip().upper()
    content = str(row.get("content") or "")
    cad_type = _extract_cad_type(row)
    cad_fields = _build_cad_fields(row, content=content)
    vlm: Optional[Dict[str, Any]] = None
    if source == "YOLO":
        raw_json = str(row.get("vlm_json") or "").strip()
        if raw_json:
            vlm = _parse_vlm_object(raw_json)
        elif content:
            vlm = _parse_vlm_object(content)
    vlm_type = ""
    if vlm:
        vlm_type = str(vlm.get("type") or "").strip().lower()
    norm = ""
    if source in {"OCR", "CAD"}:
        text_for_norm = str(row.get("raw_text") or content or "")
        norm = normalize_dimension_text(text_for_norm)
        if norm:
            norm = peel_trailing_note_for_match(norm)
    if vlm and source == "YOLO":
        # 只用结构化字段拼匹配文本，避免整段 JSON 触发 OCR 正则误检
        parts: List[str] = []
        seen: set[str] = set()

        def _add_part(val: Any) -> None:
            s = str(val or "").strip()
            if s and s not in seen:
                seen.add(s)
                parts.append(s)

        for key in (
            "raw_text",
            "prefix",
            "base_value",
            "fit_code",
            "upper_val",
            "lower_val",
            "full_description",
        ):
            _add_part(vlm.get(key))
        for step in vlm.get("steps") or []:
            if isinstance(step, dict):
                for k in ("modifier", "specification", "depth"):
                    _add_part(step.get(k))
        for frame in vlm.get("frames") or []:
            if isinstance(frame, dict):
                for k in ("feature", "tolerance", "datum", "raw_text"):
                    _add_part(frame.get(k))
        norm = normalize_dimension_text(" ".join(parts))
        norm = peel_trailing_note_for_match(norm)
    elif not norm and source == "YOLO" and not vlm:
        text_for_norm = str(row.get("raw_text") or content or "")
        if text_for_norm:
            norm = peel_trailing_note_for_match(normalize_dimension_text(text_for_norm))
    return RowMatchContext(
        source=source,
        class_name=str(row.get("class_name") or "").strip().lower(),
        content=content,
        normalized_text=norm,
        vlm=vlm,
        vlm_type=vlm_type,
        cad_type=cad_type,
        cad_fields=cad_fields,
    )


def _source_allowed(attr: AttributeDef, ctx: RowMatchContext) -> bool:
    if not attr.match_sources:
        return True
    return ctx.source in attr.match_sources


def _vlm_fields_allowed(attr: AttributeDef, ctx: RowMatchContext) -> bool:
    if not ctx.vlm:
        return False
    if not attr.vlm_types:
        return True
    if not ctx.vlm_type:
        return True
    return ctx.vlm_type in attr.vlm_types


def _ocr_suppressed(
    suppress: OcrSuppressIf,
    ctx: RowMatchContext,
    hit_ids: Sequence[str],
) -> bool:
    if suppress.vlm_types and ctx.vlm_type in suppress.vlm_types:
        return True
    if suppress.cad_types and ctx.cad_type in suppress.cad_types:
        return True
    if suppress.yolo_classes and ctx.class_name in suppress.yolo_classes:
        return True
    if suppress.matched_type_ids and any(tid in hit_ids for tid in suppress.matched_type_ids):
        return True
    return False


def _match_suppressed(
    attr: AttributeDef,
    ctx: RowMatchContext,
    hit_ids: Sequence[str],
) -> bool:
    return bool(
        attr.ocr_suppress_if and _ocr_suppressed(attr.ocr_suppress_if, ctx, hit_ids)
    )


def _has_tolerance_signals(attr: AttributeDef, ctx: RowMatchContext) -> bool:
    """是否存在公差/配合语义：以 YAML 的 ocr_regex 与 vlm/cad 非空字段为准。"""
    if ctx.normalized_text and _ocr_regex_match(attr.id, ctx.normalized_text):
        return True
    if ctx.cad_fields and attr.cad_types and ctx.cad_type in attr.cad_types:
        fields = attr.cad_nonempty_fields or attr.vlm_nonempty_fields
        if any(_cad_field_nonempty(ctx.cad_fields, fld) for fld in fields):
            return True
    if not ctx.vlm:
        return False
    if attr.vlm_types and ctx.vlm_type and ctx.vlm_type not in attr.vlm_types:
        return False
    return any(_vlm_field_nonempty(ctx.vlm, fld) for fld in (attr.vlm_nonempty_fields or ()))


def _match_dimension_tolerance(
    attr: AttributeDef,
    ctx: RowMatchContext,
    hit_ids: Sequence[str],
) -> bool:
    """尺寸公差：信任 YOLO 类别；OCR/VLM 仅认 YAML 中的公差信号。"""
    if _match_suppressed(attr, ctx, hit_ids):
        return False

    if attr.yolo_classes and ctx.class_name in attr.yolo_classes:
        return True

    return _has_tolerance_signals(attr, ctx)


def _attribute_matches(
    attr: AttributeDef,
    ctx: RowMatchContext,
    hit_ids: Sequence[str],
) -> bool:
    if attr.fallback_only:
        return False
    if not _source_allowed(attr, ctx):
        return False

    if attr.id == "dimension_tolerance":
        return _match_dimension_tolerance(attr, ctx, hit_ids)

    cls = ctx.class_name
    if attr.yolo_classes and cls in attr.yolo_classes:
        if not _match_suppressed(attr, ctx, hit_ids):
            return True
    if attr.vlm_types and ctx.vlm_type in attr.vlm_types:
        if not _match_suppressed(attr, ctx, hit_ids):
            return True
    if attr.cad_types and ctx.cad_type in attr.cad_types:
        if not _match_suppressed(attr, ctx, hit_ids):
            return True

    if _vlm_fields_allowed(attr, ctx):
        for fld in attr.vlm_nonempty_fields:
            if _vlm_field_nonempty(ctx.vlm, fld):
                return True
        if (
            attr.vlm_prefix_regex
            and _vlm_prefix_match(ctx.vlm, attr.vlm_prefix_regex)
            and not _match_suppressed(attr, ctx, hit_ids)
        ):
            return True

    if ctx.cad_fields and attr.cad_nonempty_fields:
        if not _match_suppressed(attr, ctx, hit_ids):
            if any(_cad_field_nonempty(ctx.cad_fields, fld) for fld in attr.cad_nonempty_fields):
                return True

    if ctx.normalized_text and attr.id in get_compiled_ocr_patterns():
        if not _match_suppressed(attr, ctx, hit_ids):
            if _ocr_regex_match(attr.id, ctx.normalized_text):
                return True

    return False


def classify_row_attributes(
    row: Dict[str, Any],
    pool: Optional[List[AttributeDef]] = None,
    *,
    config_dir: Optional[Path | str] = None,
) -> List[str]:
    """返回命中的类型 id 列表（有序、去重；无命中时含 fallback）。"""
    if pool is None:
        pool = load_classify_pool(config_dir)
    ctx = build_match_context(row)
    hit_ids: List[str] = []
    seen: set[str] = set()
    fallback: Optional[AttributeDef] = None

    for attr in pool:
        if attr.fallback_only:
            fallback = attr
            continue
        if attr.id == "dimension_tolerance":
            continue
        if _attribute_matches(attr, ctx, hit_ids):
            if attr.id not in seen:
                seen.add(attr.id)
                hit_ids.append(attr.id)

    tol_attr = next((a for a in pool if a.id == "dimension_tolerance"), None)
    if tol_attr and _attribute_matches(tol_attr, ctx, hit_ids):
        if tol_attr.id not in seen:
            seen.add(tol_attr.id)
            hit_ids.append(tol_attr.id)

    if not hit_ids and fallback:
        hit_ids.append(fallback.id)
    return hit_ids


def attributes_to_labels(
    attr_ids: Sequence[str],
    pool: Optional[List[AttributeDef]] = None,
    *,
    config_dir: Optional[Path | str] = None,
) -> tuple[List[str], List[str]]:
    if pool is None:
        pool = load_classify_pool(config_dir)
    by_id = {a.id: a for a in pool}
    zh, en = [], []
    for aid in attr_ids:
        a = by_id.get(aid)
        if a:
            zh.append(a.label_zh)
            en.append(a.label_en)
    return zh, en


def format_attribute_columns(attr_ids: Sequence[str]) -> tuple[str, str]:
    zh, en = attributes_to_labels(attr_ids)
    return _ATTR_SEP.join(zh), _ATTR_SEP.join(en)


def classify_export_row(row: Dict[str, Any]) -> List[str]:
    """对导出行返回属性 id 列表。"""
    return classify_row_attributes(row)


def _write_dimension_fields(
    row: Dict[str, Any],
    attr_ids: List[str],
    pool: List[AttributeDef],
) -> None:
    zh, en = attributes_to_labels(attr_ids, pool)
    row["dimension_attribute_ids"] = attr_ids
    row["dimension_attributes_zh"] = _ATTR_SEP.join(zh)
    row["dimension_attributes_en"] = _ATTR_SEP.join(en)
    row["dimension_type"] = zh[0] if zh else ""


def is_unclassified_row(row: Dict[str, Any]) -> bool:
    """判断行是否仅命中未分类兜底属性。"""
    ids = row.get("dimension_attribute_ids") or []
    return ids == [_UNCLASSIFIED_ID]


def get_attribute_pool_catalog(
    config_dir: Optional[Path | str] = None,
) -> List[Dict[str, Any]]:
    """返回属性池目录（含中英文与匹配规则说明）。"""
    return [
        {
            "id": a.id,
            "label_zh": a.label_zh,
            "label_en": a.label_en,
            "match_rules": a.match_rules,
            "yolo_classes": list(a.yolo_classes),
            "vlm_types": list(a.vlm_types),
            "cad_types": list(a.cad_types),
            "ocr_regex": list(a.ocr_regex),
            "vlm_nonempty_fields": list(a.vlm_nonempty_fields),
            "cad_nonempty_fields": list(a.cad_nonempty_fields),
            "vlm_prefix_regex": list(a.vlm_prefix_regex),
            "match_sources": list(a.match_sources),
            "fallback_only": a.fallback_only,
        }
        for a in load_classify_pool(config_dir)
    ]


def get_attribute_types_list(
    config_dir: Optional[Path | str] = None,
) -> Dict[str, Any]:
    """返回前端尺寸类型列表（不含 fallback_only 兜底项）。"""
    base = Path(config_dir).resolve() if config_dir else default_config_dir()
    types_doc_path = base / "dimension_types.yaml"
    version = ""
    if types_doc_path.is_file():
        import yaml

        with open(types_doc_path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        version = str(data.get("version") or "")
    items = [
        row
        for row in load_type_catalog(config_dir)
        if row.get("id") != _UNCLASSIFIED_ID
    ]
    # unclassified 在 types 里通常 fallback_only；catalog 已含全部，再按 pool 过滤
    pool = load_classify_pool(config_dir)
    fallback_ids = {a.id for a in pool if a.fallback_only}
    items = [x for x in items if x["id"] not in fallback_ids]
    return {"version": version, "count": len(items), "items": items}


def export_attribute_pool_catalog_json(out_path: str | Path) -> Path:
    """将属性池目录写入 JSON 文件。"""
    out = Path(out_path)
    catalog = {
        "config_dir": str(CONFIG_DIR),
        "attributes": get_attribute_pool_catalog(),
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(catalog, f, ensure_ascii=False, indent=2)
    return out


def annotate_export_rows(
    rows: List[Dict[str, Any]],
    pool: Optional[List[AttributeDef]] = None,
    *,
    config_dir: Optional[Path | str] = None,
    pool_path: Optional[Path | str] = None,
) -> List[Dict[str, Any]]:
    """为导出行写入多属性字段。

    ``pool_path`` 为兼容旧参数名，实际当作 ``config_dir`` 使用。
    """
    cfg_dir = config_dir or pool_path
    if pool is None:
        pool = load_classify_pool(cfg_dir)
    for row in rows:
        ids = classify_row_attributes(row, pool)
        _write_dimension_fields(row, ids, pool)
    return rows


def apply_dimension_types(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """为导出行写入多属性字段（兼容旧函数名）。"""
    return annotate_export_rows(rows)


def filter_unclassified_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """过滤仅命中 unclassified 的导出行。"""
    return [r for r in rows if not is_unclassified_row(r)]


def classify_and_filter_export_rows(
    rows: List[Dict[str, Any]],
    *,
    config_dir: Optional[Path | str] = None,
    pool_path: Optional[Path | str] = None,
    filter_unclassified: bool = True,
) -> List[Dict[str, Any]]:
    """分类导出行，并按需过滤未分类条目。"""
    cfg_dir = config_dir or pool_path
    pool = load_classify_pool(cfg_dir)
    kept: List[Dict[str, Any]] = []
    dropped = 0
    for row in rows:
        ids = classify_row_attributes(row, pool)
        _write_dimension_fields(row, ids, pool)
        if filter_unclassified and is_unclassified_row(row):
            dropped += 1
            continue
        kept.append(row)
    if dropped:
        logger.info("属性池过滤 unclassified: 丢弃 %d 条，保留 %d 条", dropped, len(kept))
    return kept


# 兼容旧名
def load_attribute_pool(path: Optional[Path | str] = None) -> List[AttributeDef]:
    """兼容旧 API：``path`` 视为 config_dir。"""
    return load_classify_pool(path)


def default_pool_path() -> Path:
    """兼容旧 API：返回默认配置目录。"""
    return default_config_dir()
