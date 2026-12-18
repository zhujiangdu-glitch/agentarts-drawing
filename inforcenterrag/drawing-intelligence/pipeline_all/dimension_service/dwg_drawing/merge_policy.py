"""symbol 与 CAD 合并策略：类型/类别判定。"""

from __future__ import annotations

from dimension_service.dwg_drawing.ingest import CadAnnotation


def as_type_set(items) -> frozenset[str]:
    return frozenset(str(x).strip().lower() for x in (items or []) if str(x).strip())


def as_label_set(items) -> frozenset[str]:
    return frozenset(str(x).strip() for x in (items or []) if str(x).strip())


def cad_type_key(cad: CadAnnotation) -> str:
    return (cad.cad_type or "").strip().lower()


def cad_in_type_set(cad: CadAnnotation, type_set: frozenset[str]) -> bool:
    """CAD 的 cad_type 或 categories 是否命中类型集合（大小写不敏感）。"""
    if not type_set:
        return False
    if cad_type_key(cad) in type_set:
        return True
    for cat in cad.categories or []:
        if str(cat).strip().lower() in type_set:
            return True
    return False


def cad_in_trust_types(cad: CadAnnotation, trust_cad_types: frozenset[str]) -> bool:
    return cad_in_type_set(cad, trust_cad_types)


def should_drop_unmatched_cad(cad: CadAnnotation, drop_unmatched_cad_types: frozenset[str]) -> bool:
    """未匹配 CAD 是否丢弃；类型列表含 ``*`` 表示全部丢弃。"""
    if not drop_unmatched_cad_types:
        return False
    if "*" in drop_unmatched_cad_types:
        return True
    return cad_in_type_set(cad, drop_unmatched_cad_types)


def all_cads_trusted(
    matches: list[tuple],
    trust_cad_types: frozenset[str],
) -> bool:
    if not matches or not trust_cad_types:
        return False
    return all(cad_in_trust_types(item[0], trust_cad_types) for item in matches)


def yolo_class_requires_vlm(symbol_label: str, force_vlm_yolo_classes: frozenset[str]) -> bool:
    if not force_vlm_yolo_classes:
        return False
    label = str(symbol_label or "").strip()
    return label in force_vlm_yolo_classes
