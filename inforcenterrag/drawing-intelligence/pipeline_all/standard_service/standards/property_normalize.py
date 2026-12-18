"""标准草稿受审字段与字段库对齐。"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from drawing_review_service.rules.nl_rule_parse.field_library import fetch_template_fields
from pipeline_shared.text_rule_applicability import normalize_title_block_property


@lru_cache(maxsize=1)
def title_block_field_names() -> tuple[str, ...]:
    try:
        fields = fetch_template_fields("", "title_block")
    except Exception:
        return ()
    return tuple(fields)


def normalize_draft_property(raw: Any, *, grain: str, target: str) -> str:
    """草稿 property 仅允许字段库中的标题栏 label，否则为全部属性。"""
    return normalize_title_block_property(
        raw,
        grain=grain,
        target=target,
        allowed_fields=title_block_field_names(),
    )
