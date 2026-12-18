"""任务 media_type 与规则 drawing_formats 匹配。"""

from __future__ import annotations

from typing import Any, List, Sequence

# 与 Demo UI FORMAT_OPTIONS 一致
MEDIA_TYPE_TO_DRAWING_FORMAT: dict[str, str] = {
    "pdf": "PDF",
    "dwg": "DWG",
    "prt": "Prt",
    "image": "PDF",
}


def job_drawing_format(media_type: str) -> str:
    """将任务 media_type 映射为规则上的审查图纸格式标签。"""
    key = str(media_type or "image").strip().lower()
    return MEDIA_TYPE_TO_DRAWING_FORMAT.get(key, "PDF")


def rule_supports_drawing_format(rule: Any, job_format: str) -> bool:
    """规则是否声明支持当前图纸格式。"""
    formats = [str(x).strip() for x in (getattr(rule, "drawing_formats", None) or ["PDF"]) if str(x).strip()]
    if not formats:
        formats = ["PDF"]
    return job_format in formats


def filter_rule_ids_by_drawing_format(
    registry: Any,
    rule_ids: Sequence[str],
    media_type: str,
) -> List[str]:
    """仅保留与任务图纸格式匹配的启用规则 id。"""
    job_format = job_drawing_format(media_type)
    kept: List[str] = []
    for rid in rule_ids:
        rule = registry.get_rule(str(rid))
        if rule is None or not getattr(rule, "enabled", True):
            continue
        if rule_supports_drawing_format(rule, job_format):
            kept.append(str(rid))
    return kept
