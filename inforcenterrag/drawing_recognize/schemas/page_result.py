"""冻结页面已经消费的结果形状。

绘图区沿用 dimension ``pages[].rows[]``。
文本四块沿用 ``text_areas``（扁平数组或 ``{items}``）以及 ``box_page_norm``、``page_size``。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

TEXT_AREA_LABELS: Dict[str, str] = {
    "title_block": "标题栏",
    "bom": "明细栏",
    "revisions": "变更栏",
    "technical_requirements": "技术要求",
    "additional_block": "附加栏",
}


def parse_pages_spec(pages: Optional[str]) -> Optional[List[int]]:
    """解析 ``1,2`` / ``1``。空串表示不限制页码。"""
    if pages is None or not str(pages).strip():
        return None
    out: List[int] = []
    for part in str(pages).replace("，", ",").split(","):
        part = part.strip()
        if not part:
            continue
        value = int(part)
        if value < 1:
            raise ValueError(f"页码必须从 1 开始: {value}")
        out.append(value)
    return out or None


def _as_items(block: Any) -> List[Any]:
    if isinstance(block, dict) and "items" in block:
        items = block.get("items")
        return list(items) if isinstance(items, list) else []
    if isinstance(block, list):
        return list(block)
    if block is None:
        return []
    return [block]


def wrap_text_areas(raw: Any) -> Dict[str, Dict[str, Any]]:
    """把流水线的扁平四块收成页面可直接读的 ``{label,count,items}``。"""
    source = raw if isinstance(raw, dict) else {}
    wrapped: Dict[str, Dict[str, Any]] = {}
    for key, label in TEXT_AREA_LABELS.items():
        items = _as_items(source.get(key))
        wrapped[key] = {"label": label, "count": len(items), "items": items}
    return wrapped


def build_parse_payload(
    *,
    page_1based: int,
    source_path: str,
    source_filename: str,
    text_areas: Any,
    page_size: Optional[Dict[str, Any]] = None,
    text_area_regions: Optional[Dict[str, Any]] = None,
    parse_warnings: Optional[List[str]] = None,
    pipeline_status: str = "",
    error_message: str = "",
) -> Dict[str, Any]:
    """组装 ``GET /api/jobs/{id}/parse`` 的正文。"""
    warnings = [item for item in (parse_warnings or []) if item]
    if error_message and error_message not in warnings:
        warnings.append(error_message)
    return {
        "page_1based": int(page_1based),
        "source_filename": source_filename,
        "source_path": source_path,
        "image_path": source_path,
        "page_size": dict(page_size or {}),
        "text_area_regions": dict(text_area_regions or {}),
        "text_areas": wrap_text_areas(text_areas),
        "parse_warnings": warnings,
        "pipeline_status": pipeline_status,
    }
