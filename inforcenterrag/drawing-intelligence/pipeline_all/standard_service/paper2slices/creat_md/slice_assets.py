from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import cv2

from creat_md.config import (
    ASSET_CROP_PAD_PX,
    CAPTION_LABELS,
    FIGURE_LABELS,
    NESTED_CONTAINMENT_MIN,
)
from creat_md.layout_utils import clamp_box, suppress_nested_boxes
from creat_md.page_bands import (
    _apply_caption_unions,
    _caption_for_figure,
    box_vertical_overlap,
)
from creat_md.slice_by_title import (
    _load_page_layout_boxes,
    iter_slice_page_bands,
)

logger = logging.getLogger(__name__)

SLICE_ASSETS_SUBDIR = "slice_assets"
FIGURE_IN_SLICE_OVERLAP_MIN = 0.35
MIN_ASSET_BOX_AREA = 1200
LABEL_CN = {"image": "图", "chart": "图", "table": "表"}


def _content_box_area(box: list[int]) -> int:
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])


def _collect_page_figures(
    boxes: list[dict[str, Any]],
) -> tuple[list[tuple[str, list[int]]], list[tuple[str, list[int]]]]:
    figures: list[tuple[str, list[int]]] = []
    captions: list[tuple[str, list[int]]] = []
    for b in boxes:
        label = b["label"]
        box = b["box"]
        if label in FIGURE_LABELS:
            figures.append((label, box))
        elif label in CAPTION_LABELS:
            captions.append((label, box))
    figures = suppress_nested_boxes(figures, NESTED_CONTAINMENT_MIN)
    figures = _apply_caption_unions(figures, captions)
    return figures, captions


def extract_and_save_slice_assets(
    titles: list,
    group: list[int],
    next_title_index: int | None,
    *,
    render_dir: Path,
    layout_dir: Path,
    last_body_page: int,
    slice_id: str,
    assets_root: Path,
) -> list[dict[str, Any]]:
    """从切片竖向带内裁剪图/表，保存到 slice_assets/<slice_id>/。"""
    slice_dir = assets_root / slice_id
    slice_dir.mkdir(parents=True, exist_ok=True)

    layout_cache: dict[int, list[dict[str, Any]]] = {}
    label_counters: dict[str, int] = {}
    assets: list[dict[str, Any]] = []

    for band in iter_slice_page_bands(
        titles,
        group,
        next_title_index,
        render_dir=render_dir,
        layout_dir=layout_dir,
        last_body_page=last_body_page,
        mask_noise=True,
        layout_cache=layout_cache,
    ):
        pidx = band.page_index
        render_path = render_dir / f"page_{pidx:04d}.jpg"
        page = cv2.imread(str(render_path))
        if page is None:
            continue
        h, w = page.shape[:2]
        boxes = _load_page_layout_boxes(layout_dir, pidx, render_dir, layout_cache)
        figures, captions = _collect_page_figures(boxes)

        for fi, (flabel, fbox) in enumerate(figures):
            if _content_box_area(fbox) < MIN_ASSET_BOX_AREA:
                continue
            if box_vertical_overlap(fbox, band.ya, band.yb) < FIGURE_IN_SLICE_OVERLAP_MIN:
                continue

            label_counters[flabel] = label_counters.get(flabel, 0) + 1
            seq = label_counters[flabel]
            fname = f"{flabel}_{seq:02d}.jpg"
            rel_path = f"{SLICE_ASSETS_SUBDIR}/{slice_id}/{fname}"
            abs_path = assets_root / slice_id / fname

            crop_box = clamp_box(
                [
                    fbox[0] - ASSET_CROP_PAD_PX,
                    fbox[1] - ASSET_CROP_PAD_PX,
                    fbox[2] + ASSET_CROP_PAD_PX,
                    fbox[3] + ASSET_CROP_PAD_PX,
                ],
                w,
                h,
            )
            if not crop_box:
                continue
            x1, y1, x2, y2 = crop_box
            cv2.imwrite(str(abs_path), page[y1:y2, x1:x2])

            caption = _caption_for_figure(fi, flabel, captions, figures)
            label_cn = LABEL_CN.get(flabel, flabel)
            asset_id = f"{slice_id}_{flabel}_{seq:02d}"
            assets.append({
                "asset_id": asset_id,
                "label": flabel,
                "label_cn": label_cn,
                "image": rel_path,
                "page_index": pidx,
                "box": fbox,
                "caption": caption,
                "order": pidx * 100_000 + int(fbox[1]),
            })

    assets.sort(key=lambda a: a["order"])
    if assets:
        logger.debug("切片 %s 提取 %d 个图/表资产", slice_id, len(assets))
    return assets
