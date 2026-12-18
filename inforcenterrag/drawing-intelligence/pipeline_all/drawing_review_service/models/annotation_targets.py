"""标注信息审核目标：以属性池细类为准，兼容 YOLO 检测粗类。"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Set

from drawing_review_service.models.schemas import ANNOTATION_CLASS_LABELS, KNOWN_ANNOTATION_CLASSES

logger = logging.getLogger(__name__)

# YOLO 检测粗类 → 属性池细类 id（与 dimension_attribute_pool.yaml 对齐）
DETECTION_CLASS_TO_ATTRIBUTE: Dict[str, str] = {
    "dimension": "dimension_tolerance",
    "gdt": "geometric_tolerance",
    "hole": "hole",
    "roughness": "roughness",
}

# 历史规则 target_area_or_class → 现行属性池 id（存盘迁移 / 匹配 / 校验兼容）
LEGACY_ATTRIBUTE_ALIASES: Dict[str, str] = {
    "symmetric_tolerance": "dimension_tolerance",
    "asymmetric_tolerance": "dimension_tolerance",
    "hole_annotation": "hole",
    "surface_roughness": "roughness",
}

YOLO_CLASS_DEFAULT_ATTRIBUTES: Dict[str, tuple[str, ...]] = {
    k: (v,) for k, v in DETECTION_CLASS_TO_ATTRIBUTE.items()
}

_CATALOG_TTL_SEC = 300.0
_catalog_cache: List[Dict[str, Any]] = []
_catalog_fetched_at: float = 0.0


def _catalog_is_fresh() -> bool:
    return bool(_catalog_cache) and (time.monotonic() - _catalog_fetched_at) < _CATALOG_TTL_SEC


def set_attribute_catalog_cache(items: List[Dict[str, Any]]) -> None:
    """测试或启动时注入属性池缓存。"""
    global _catalog_cache, _catalog_fetched_at
    _catalog_cache = list(items)
    _catalog_fetched_at = time.monotonic()


def load_attribute_catalog(*, force_refresh: bool = False) -> List[Dict[str, Any]]:
    global _catalog_cache, _catalog_fetched_at
    if not force_refresh and _catalog_is_fresh():
        return _catalog_cache

    from drawing_review_service.parse.dimension_client import DimensionServiceError, get_dimension_client

    client = get_dimension_client()
    if client is None:
        logger.warning("dimension 客户端未配置，属性池为空")
        return _catalog_cache

    try:
        data = client.fetch_attribute_types()
        items = data.get("items") or []
        _catalog_cache = [
            {
                "id": str(item.get("id") or ""),
                "label_zh": str(item.get("label_zh") or item.get("id") or ""),
                "label_en": str(item.get("label_en") or ""),
            }
            for item in items
            if isinstance(item, dict) and item.get("id")
        ]
        _catalog_fetched_at = time.monotonic()
    except DimensionServiceError as e:
        logger.warning("拉取属性池失败: %s", e)
    except Exception:
        logger.exception("拉取属性池异常")

    return _catalog_cache


def list_annotation_attributes(*, include_unclassified: bool = False) -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    for item in load_attribute_catalog():
        if item.get("fallback_only") and not include_unclassified:
            continue
        rows.append(
            {
                "id": str(item["id"]),
                "label": str(item.get("label_zh") or item["id"]),
                "group": "attribute",
            }
        )
    return rows


def list_detection_classes() -> List[Dict[str, str]]:
    return [
        {"id": k, "label": ANNOTATION_CLASS_LABELS.get(k, k), "group": "detection"}
        for k in sorted(KNOWN_ANNOTATION_CLASSES)
    ]


def list_legacy_detection_aliases() -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    for coarse_id, attr_id in DETECTION_CLASS_TO_ATTRIBUTE.items():
        rows.append(
            {
                "id": coarse_id,
                "attribute_id": attr_id,
                "label": annotation_target_label(attr_id),
                "legacy_label": ANNOTATION_CLASS_LABELS.get(coarse_id, coarse_id),
            }
        )
    return rows


def list_all_annotation_targets(*, include_unclassified: bool = False) -> List[Dict[str, str]]:
    return list_annotation_attributes(include_unclassified=include_unclassified)


def valid_annotation_target_ids(*, include_unclassified: bool = False) -> Set[str]:
    ids = {item["id"] for item in list_annotation_attributes(include_unclassified=include_unclassified)}
    ids.update(KNOWN_ANNOTATION_CLASSES)
    ids.update(LEGACY_ATTRIBUTE_ALIASES.keys())
    ids.update(LEGACY_ATTRIBUTE_ALIASES.values())
    return ids


def is_detection_class(target_id: str) -> bool:
    return target_id in KNOWN_ANNOTATION_CLASSES


def resolve_target_attribute_ids(target_id: str) -> Set[str]:
    if is_detection_class(target_id):
        return {DETECTION_CLASS_TO_ATTRIBUTE[target_id]}
    mapped = LEGACY_ATTRIBUTE_ALIASES.get(target_id)
    if mapped:
        return {mapped}
    return {target_id}


def annotation_target_label(target_id: str) -> str:
    if target_id in LEGACY_ATTRIBUTE_ALIASES:
        return annotation_target_label(LEGACY_ATTRIBUTE_ALIASES[target_id])
    if is_detection_class(target_id):
        attr_id = DETECTION_CLASS_TO_ATTRIBUTE.get(target_id, "")
        if attr_id and attr_id != target_id:
            return annotation_target_label(attr_id)
        for item in load_attribute_catalog():
            if item.get("id") == target_id:
                return str(item.get("label_zh") or target_id)
        return ANNOTATION_CLASS_LABELS.get(target_id, target_id)
    for item in load_attribute_catalog():
        if item.get("id") == target_id:
            return str(item.get("label_zh") or target_id)
    return target_id


def annotation_matches_target(annotation: Any, target_id: str) -> bool:
    class_name = str(getattr(annotation, "class_name", "") or "").strip().lower()
    attr_ids = [str(x) for x in (getattr(annotation, "attribute_ids", None) or []) if str(x)]
    desired = resolve_target_attribute_ids(target_id)

    if any(aid in desired for aid in attr_ids):
        return True

    if class_name in DETECTION_CLASS_TO_ATTRIBUTE:
        mapped = DETECTION_CLASS_TO_ATTRIBUTE[class_name]
        if mapped in desired:
            return True

    return False


def filter_annotations_for_target(annotations: List[Any], target_id: str) -> List[Any]:
    return [a for a in annotations if annotation_matches_target(a, target_id)]
