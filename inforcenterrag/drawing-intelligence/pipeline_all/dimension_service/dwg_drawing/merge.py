"""layout 过滤、symbol 合并 → 统一标注记录（一条逻辑标注一条）。"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List

from dimension_service.dwg_drawing.geometry import cover_ratio, iou, max_drawing_cover, normalize_xyxy
from dimension_service.dwg_drawing.ingest import CadAnnotation
from dimension_service.dwg_drawing.merge_policy import (
    all_cads_trusted,
    cad_in_trust_types,
    should_drop_unmatched_cad,
    yolo_class_requires_vlm,
)


@dataclass
class UnifiedAnnotation:
    """合并后的单条标注（export 前内部形态）。"""

    bbox: List[float]
    content: str
    origin: str  # cad | symbol | merged
    cad_type: str = ""
    categories: List[str] = field(default_factory=list)
    symbol_label: str = ""
    confidence: float = 0.0
    matched: bool = False
    extras: Dict[str, Any] = field(default_factory=dict)


@dataclass
class SymbolVlmTask:
    """需对 symbol 裁切走 VLM 的任务（冲突消歧或强制 VLM 类别）。"""

    symbol_index: int
    symbol_xyxy: List[float]
    symbol_label: str
    symbol_confidence: float
    cad_matches: List[tuple[CadAnnotation, float]]
    task_kind: str = "conflict"  # conflict | force_yolo_class | symbol_only | matched_vlm
    crop_xyxy: List[float] | None = None  # 非空时裁切/输出 bbox 用此框（如 matched_bbox_source=cad）


# 兼容旧名
SymbolCadConflict = SymbolVlmTask


def _drawing_boxes(layout_dets: List[dict], *, drawing_class: str, conf_min: float) -> List[List[float]]:
    boxes: List[List[float]] = []
    dc = drawing_class.strip().lower()
    for det in layout_dets:
        if float(det.get("confidence") or 0) < conf_min:
            continue
        label = str(det.get("label") or det.get("class_name") or "").strip().lower()
        if label != dc:
            continue
        bbox = det.get("bbox") or det.get("xyxy") or []
        if len(bbox) >= 4:
            boxes.append(normalize_xyxy(bbox))
    return boxes


def filter_by_drawing_area(
    items: List[CadAnnotation],
    layout_dets: List[dict],
    *,
    drawing_class: str,
    layout_conf: float,
    min_cover: float,
) -> tuple[List[CadAnnotation], int]:
    drawing_boxes = _drawing_boxes(layout_dets, drawing_class=drawing_class, conf_min=layout_conf)
    if not drawing_boxes:
        return items, 0
    kept: List[CadAnnotation] = []
    dropped = 0
    for item in items:
        if max_drawing_cover(item.bbox_px, drawing_boxes) >= min_cover:
            kept.append(item)
        else:
            dropped += 1
    return kept, dropped


def _normalize_source(value: str, *, allowed: frozenset[str], default: str) -> str:
    normalized = str(value or default).strip().lower()
    return normalized if normalized in allowed else default


def _pair_matches(
    cad_bbox: List[float],
    sym_bbox: List[float],
    *,
    source_in_symbol_ratio: float,
    source_symbol_iou_ratio: float,
) -> tuple[bool, float, float]:
    """判定 CAD↔symbol 是否匹配，并返回 (cover, iou)。"""
    cover = cover_ratio(cad_bbox, sym_bbox)
    overlap = iou(cad_bbox, sym_bbox)
    matched = cover >= source_in_symbol_ratio
    if not matched and source_symbol_iou_ratio > 0:
        matched = overlap >= source_symbol_iou_ratio
    return matched, cover, overlap


def _pair_rank(cover: float, overlap: float, *, source_in_symbol_ratio: float, source_symbol_iou_ratio: float) -> float:
    """匹配强度：用于同一 CAD 多 symbol 候选时择优。"""
    cover_score = cover / source_in_symbol_ratio if cover >= source_in_symbol_ratio else 0.0
    iou_score = overlap / source_symbol_iou_ratio if source_symbol_iou_ratio > 0 and overlap >= source_symbol_iou_ratio else 0.0
    return max(cover_score, iou_score)


def _merged_annotation(cad: CadAnnotation, sym: dict) -> UnifiedAnnotation:
    return UnifiedAnnotation(
        bbox=list(sym["xyxy"]),
        content=cad.raw_text or sym["label"],
        origin="merged",
        cad_type=cad.cad_type,
        categories=list(cad.categories),
        symbol_label=sym["label"],
        confidence=max(float(sym["confidence"]), 0.0),
        matched=True,
        extras=dict(cad.extras),
    )


def _configured_match_annotation(
    cad: CadAnnotation,
    sym: dict,
    *,
    bbox_source: str,
    text_source: str,
    cover: float,
    overlap: float,
) -> UnifiedAnnotation:
    bbox = list(cad.bbox_px if bbox_source == "cad" else sym["xyxy"])
    content = (cad.raw_text or sym["label"]).strip() if text_source == "cad" else sym["label"]
    extras = dict(cad.extras)
    extras.update(
        {
            "merge_bbox_source": bbox_source,
            "merge_text_source": text_source,
            "merge_cover_ratio": round(cover, 4),
            "merge_iou": round(overlap, 4),
        }
    )
    return UnifiedAnnotation(
        bbox=bbox,
        content=content,
        origin="merged",
        cad_type=cad.cad_type,
        categories=list(cad.categories),
        symbol_label=sym["label"],
        confidence=max(float(sym["confidence"]), 0.0),
        matched=True,
        extras=extras,
    )


def _cad_only_annotation(cad: CadAnnotation, *, resolved: str = "") -> UnifiedAnnotation:
    extras = dict(cad.extras)
    if resolved:
        extras["conflict_resolved"] = resolved
    return UnifiedAnnotation(
        bbox=list(cad.bbox_px),
        content=(cad.raw_text or "").strip(),
        origin="cad",
        cad_type=cad.cad_type,
        categories=list(cad.categories),
        confidence=0.0,
        matched=False,
        extras=extras,
    )


def merge_symbol_with_cad(
    cad_items: List[CadAnnotation],
    symbol_dets: List[dict],
    *,
    source_in_symbol_ratio: float,
    source_symbol_iou_ratio: float = 0.0,
    matched_bbox_source: str = "yolo",
    matched_text_source: str = "cad",
    keep_symbol_only: bool,
    drop_unmatched_cad_types: frozenset[str] | None = None,
    trust_cad_types: frozenset[str] | None = None,
    force_vlm_yolo_classes: frozenset[str] | None = None,
) -> tuple[List[UnifiedAnnotation], dict, List[SymbolVlmTask]]:
    """symbol 与源框合并：cover 或 IoU 达阈值视为匹配；匹配后可配置坐标/文本来源。"""
    trust_types = trust_cad_types or frozenset()
    drop_types = drop_unmatched_cad_types or frozenset()
    force_vlm_classes = force_vlm_yolo_classes or frozenset()
    bbox_source = _normalize_source(matched_bbox_source, allowed=frozenset({"cad", "yolo"}), default="yolo")
    text_source = _normalize_source(matched_text_source, allowed=frozenset({"cad", "vlm"}), default="cad")
    use_legacy_merge = bbox_source == "yolo" and text_source == "cad"

    stats = {
        "cad_count": len(cad_items),
        "symbol_count": len(symbol_dets),
        "merged": 0,
        "configured_match": 0,
        "cad_only": 0,
        "symbol_only": 0,
        "dropped_symbol": 0,
        "dropped_source": 0,
        "conflict_groups": 0,
        "conflict_cad_count": 0,
        "cad_trusted": 0,
        "force_vlm_tasks": 0,
        "matched_vlm_tasks": 0,
        "symbol_only_vlm_tasks": 0,
    }
    symbols: List[dict] = []
    for det in symbol_dets:
        bbox = det.get("bbox") or det.get("xyxy") or []
        if len(bbox) < 4:
            continue
        symbols.append(
            {
                "xyxy": normalize_xyxy(bbox),
                "label": str(det.get("label") or ""),
                "confidence": float(det.get("confidence") or 0),
                "used": False,
            }
        )

    cad_best: List[tuple[int, float, float, float]] = []
    for cad in cad_items:
        best_i = -1
        best_rank = 0.0
        best_cover = 0.0
        best_overlap = 0.0
        for i, sym in enumerate(symbols):
            matched, cover, overlap = _pair_matches(
                cad.bbox_px,
                sym["xyxy"],
                source_in_symbol_ratio=source_in_symbol_ratio,
                source_symbol_iou_ratio=source_symbol_iou_ratio,
            )
            if not matched:
                continue
            rank = _pair_rank(
                cover,
                overlap,
                source_in_symbol_ratio=source_in_symbol_ratio,
                source_symbol_iou_ratio=source_symbol_iou_ratio,
            )
            if rank > best_rank:
                best_rank = rank
                best_i = i
                best_cover = cover
                best_overlap = overlap
        cad_best.append((best_i, best_cover, best_overlap, best_rank))

    grouped: dict[int, List[tuple[CadAnnotation, float, float]]] = defaultdict(list)
    matched_cad_indices: set[int] = set()
    for idx, cad in enumerate(cad_items):
        sym_i, cover, overlap, _rank = cad_best[idx]
        if sym_i < 0:
            continue
        grouped[sym_i].append((cad, cover, overlap))
        matched_cad_indices.add(idx)

    unified: List[UnifiedAnnotation] = []
    vlm_tasks: List[SymbolVlmTask] = []

    for sym_i, matches in grouped.items():
        sym = symbols[sym_i]
        sym["used"] = True

        if len(matches) == 1:
            cad, cover, overlap = matches[0]
            cad_match_tuple = (cad, cover)
            if cad_in_trust_types(cad, trust_types):
                stats["cad_trusted"] += 1
                stats["cad_only"] += 1
                unified.append(_cad_only_annotation(cad, resolved="cad_trusted"))
                continue
            if yolo_class_requires_vlm(sym["label"], force_vlm_classes):
                stats["force_vlm_tasks"] += 1
                vlm_tasks.append(
                    SymbolVlmTask(
                        symbol_index=sym_i,
                        symbol_xyxy=list(sym["xyxy"]),
                        symbol_label=sym["label"],
                        symbol_confidence=float(sym["confidence"]),
                        cad_matches=[cad_match_tuple],
                        task_kind="force_yolo_class",
                    )
                )
                continue
            if text_source == "vlm":
                crop_bbox = list(cad.bbox_px if bbox_source == "cad" else sym["xyxy"])
                stats["matched_vlm_tasks"] += 1
                vlm_tasks.append(
                    SymbolVlmTask(
                        symbol_index=sym_i,
                        symbol_xyxy=list(sym["xyxy"]),
                        symbol_label=sym["label"],
                        symbol_confidence=float(sym["confidence"]),
                        cad_matches=[cad_match_tuple],
                        task_kind="matched_vlm",
                        crop_xyxy=crop_bbox,
                    )
                )
                continue
            if use_legacy_merge:
                stats["merged"] += 1
                unified.append(_merged_annotation(cad, sym))
                continue
            stats["configured_match"] += 1
            unified.append(
                _configured_match_annotation(
                    cad,
                    sym,
                    bbox_source=bbox_source,
                    text_source=text_source,
                    cover=cover,
                    overlap=overlap,
                )
            )
            continue

        if all_cads_trusted(matches, trust_types):
            stats["cad_trusted"] += len(matches)
            stats["cad_only"] += len(matches)
            for cad, *_rest in matches:
                unified.append(_cad_only_annotation(cad, resolved="cad_trusted"))
            continue

        stats["conflict_groups"] += 1
        stats["conflict_cad_count"] += len(matches)
        vlm_tasks.append(
            SymbolVlmTask(
                symbol_index=sym_i,
                symbol_xyxy=list(sym["xyxy"]),
                symbol_label=sym["label"],
                symbol_confidence=float(sym["confidence"]),
                cad_matches=list(matches),
                task_kind="conflict",
            )
        )

    for idx, cad in enumerate(cad_items):
        if idx in matched_cad_indices:
            continue
        if should_drop_unmatched_cad(cad, drop_types):
            stats["dropped_source"] += 1
        else:
            stats["cad_only"] += 1
            unified.append(_cad_only_annotation(cad))

    if keep_symbol_only:
        for sym_i, sym in enumerate(symbols):
            if sym["used"]:
                continue
            stats["symbol_only"] += 1
            stats["symbol_only_vlm_tasks"] += 1
            vlm_tasks.append(
                SymbolVlmTask(
                    symbol_index=sym_i,
                    symbol_xyxy=list(sym["xyxy"]),
                    symbol_label=sym["label"],
                    symbol_confidence=float(sym["confidence"]),
                    cad_matches=[],
                    task_kind="symbol_only",
                )
            )
    else:
        for sym in symbols:
            if not sym["used"]:
                stats["dropped_symbol"] += 1

    return unified, stats, vlm_tasks

