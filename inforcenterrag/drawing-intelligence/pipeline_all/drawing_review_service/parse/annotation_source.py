"""标注展示用来源（透传管线导出行 source，OCR 裁切路径除外）。"""

from __future__ import annotations

from typing import Sequence


def resolve_annotation_display_source(
    *,
    row_src: str = "",
    attribute_ids: Sequence[str] | None = None,
    class_name: str = "",
    crop_path: str = "",
) -> str:
    """将管线导出行来源映射为前端展示 source。

    仅做透传：``CAD`` / ``YOLO`` / ``OCR`` 与 dimension 导出一致；
    裁切图落在 ``ocr_crops/`` 目录时强制为 ``OCR``（PDF OCR 行）。
    """
    del attribute_ids, class_name  # 保留签名，供调用方兼容

    if crop_path and "/ocr_crops/" in crop_path.replace("\\", "/"):
        return "OCR"

    src = (row_src or "YOLO").strip().upper()
    if src in {"OCR", "CAD", "YOLO"}:
        return src
    return "YOLO"
