"""DI dimension_service 导出行 → dimension_models 参数提取。

可消费：
- dimension task ``result.pages[].rows[]``（含 ``dimension_attribute_ids`` / ``content`` / ``vlm_json``）
- 网关 ``AnnotationRecord`` 风格字典（``attribute_ids`` / ``content`` / ``vlm_json``）
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Sequence

from audit_engine_service.dimension_models import MODEL_REGISTRY, Source
from audit_engine_service.dimension_models.enums import AttributeId

# 与 drawing_review_service.models.annotation_targets.LEGACY_ATTRIBUTE_ALIASES 对齐
_LEGACY_ATTRIBUTE_ALIASES: Dict[str, str] = {
    "symmetric_tolerance": "dimension_tolerance",
    "asymmetric_tolerance": "dimension_tolerance",
    "hole_annotation": "hole",
    "surface_roughness": "roughness",
}


def normalize_attribute_id(attr_id: str) -> str:
    raw = str(attr_id or "").strip()
    return _LEGACY_ATTRIBUTE_ALIASES.get(raw, raw)


def _parse_vlm_json(value: Any) -> Optional[Dict[str, Any]]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            obj = json.loads(text)
        except json.JSONDecodeError:
            return None
        return obj if isinstance(obj, dict) else None
    return None


def _bbox_from_detection_box(value: Any) -> Optional[List[float]]:
    if isinstance(value, (list, tuple)) and len(value) >= 4:
        try:
            return [float(value[0]), float(value[1]), float(value[2]), float(value[3])]
        except (TypeError, ValueError):
            return None
    if isinstance(value, str) and value.strip():
        parts = [p.strip() for p in value.split(",")]
        if len(parts) >= 4:
            try:
                return [float(parts[0]), float(parts[1]), float(parts[2]), float(parts[3])]
            except ValueError:
                return None
    return None


def _row_attribute_ids(row: Dict[str, Any]) -> List[str]:
    ids = row.get("dimension_attribute_ids")
    if ids is None:
        ids = row.get("attribute_ids")
    out: List[str] = []
    for x in ids or []:
        s = str(x).strip()
        if s:
            out.append(s)
    return out


def parse_dimension_row(row: Dict[str, Any]) -> List[Dict[str, Any]]:
    """对单行解析产物做参数提取，返回每个 attribute_id 一条结果。"""
    attr_ids = _row_attribute_ids(row)
    raw_json = _parse_vlm_json(row.get("vlm_json"))
    raw_text = str(row.get("content") or "").strip()
    if not raw_text and raw_json:
        raw_text = str(raw_json.get("raw_text") or "").strip()
    summary = str(row.get("summary") or row.get("vlm_summary") or "").strip()
    src = Source.from_value(str(row.get("source") or "OCR"))
    conf = row.get("confidence")
    confidence: Optional[float] = None
    if conf is not None and str(conf).strip() != "":
        try:
            confidence = float(conf)
        except (TypeError, ValueError):
            confidence = None
    bbox = _bbox_from_detection_box(row.get("detection_box") or row.get("bbox"))
    all_ids = [normalize_attribute_id(a) for a in attr_ids]
    index = int(row.get("index") or 0)
    region = str(row.get("region") or "")

    results: List[Dict[str, Any]] = []
    for raw_attr, attr_id in zip(attr_ids, all_ids):
        try:
            aid = AttributeId(attr_id)
        except ValueError:
            results.append(
                {
                    "attribute_id": raw_attr,
                    "normalized_attribute_id": attr_id,
                    "parse_ok": False,
                    "parse_errors": [f"未知属性 id: {attr_id}"],
                    "base_params": {},
                    "params": {},
                }
            )
            continue

        model_cls = MODEL_REGISTRY.get(aid)
        if model_cls is None:
            results.append(
                {
                    "attribute_id": raw_attr,
                    "normalized_attribute_id": attr_id,
                    "parse_ok": False,
                    "parse_errors": ["模型未实现"],
                    "base_params": {},
                    "params": {},
                }
            )
            continue

        model = model_cls(
            index=index,
            region=region,
            raw_text=raw_text,
            raw_json=raw_json,
            summary=summary,
            source=src,
            all_attribute_ids=all_ids,
            confidence=confidence,
            bbox=bbox,
        )
        results.append(
            {
                "attribute_id": raw_attr,
                "normalized_attribute_id": attr_id,
                "parse_ok": bool(model.parse_ok),
                "parse_errors": list(model.parse_errors),
                "base_params": model.base_fields(),
                "params": model.business_fields(),
            }
        )
    return results


def parse_dimension_task_result(
    task_or_result: Dict[str, Any],
    *,
    page_index: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """解析 dimension task JSON 或其中的 ``result`` 块。"""
    result = task_or_result.get("result") if "result" in task_or_result else task_or_result
    pages = (result or {}).get("pages") or []
    out: List[Dict[str, Any]] = []
    for page in pages:
        if not isinstance(page, dict):
            continue
        pi = page.get("page_index")
        if page_index is not None and pi is not None and int(pi) != int(page_index):
            continue
        for row in page.get("rows") or []:
            if not isinstance(row, dict):
                continue
            parsed = parse_dimension_row(row)
            for item in parsed:
                item["page_index"] = pi
                item["row_index"] = row.get("index")
                item["content"] = row.get("content")
                out.append(item)
    return out


def summarize_parse_results(items: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    total = len(items)
    ok = sum(1 for x in items if x.get("parse_ok"))
    by_attr: Dict[str, Dict[str, int]] = {}
    for x in items:
        key = str(x.get("normalized_attribute_id") or x.get("attribute_id") or "")
        slot = by_attr.setdefault(key, {"total": 0, "ok": 0, "fail": 0})
        slot["total"] += 1
        if x.get("parse_ok"):
            slot["ok"] += 1
        else:
            slot["fail"] += 1
    return {
        "total": total,
        "ok": ok,
        "fail": total - ok,
        "ok_rate": (ok / total) if total else 0.0,
        "by_attribute": by_attr,
    }
