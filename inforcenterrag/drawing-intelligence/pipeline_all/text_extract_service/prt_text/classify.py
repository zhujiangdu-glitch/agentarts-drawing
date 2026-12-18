"""PRT Stage4a 打标：转调共用 ``stage4a_tag``。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from text_extract_service.dwg_text.structure_runner import tags_to_display_labels, tags_to_table_types
from text_extract_service.pipeline.stage4a_tag import (
    call_stage4a_vlm,
    classify_table_crop_stage4a,
)


def call_vlm_json(image_path: Path, prompt: str, *, image_uris: list[str] | None = None, timeout: int = 300) -> dict[str, Any]:
    """兼容旧调用：单图或多图 URI。"""
    from text_extract_service.pipeline.stage4a_tag import _image_to_data_uri
    from PIL import Image

    uris = list(image_uris or [])
    if not uris:
        uris = [_image_to_data_uri(Image.open(image_path).convert("RGB"))]
    return call_stage4a_vlm(uris, prompt, timeout=timeout)


def classify_region_crop(
    crop_path: Path,
    *,
    cells: list[dict] | None = None,
    page_1based: int = 1,
    total_pages: int = 1,
) -> dict[str, Any]:
    """对 region 裁片做 Stage4a 细标签打标。"""
    cls = classify_table_crop_stage4a(
        crop_path,
        cells=cells,
        page_1based=page_1based,
        total_pages=total_pages,
    )
    tags = list(cls.get("tags") or ["other"])
    return {
        **cls,
        "tags": tags,
        "tag_labels": tags_to_display_labels(tags),
        "table_types": tags_to_table_types(tags),
    }
