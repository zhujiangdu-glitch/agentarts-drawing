from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from creat_md.catalog_tree import TitleNode
from creat_md.config import NOISE_LABELS, PAGE_X_MARGIN_RATIO
from creat_md.layout_utils import parse_layout_boxes
from creat_md.page_bands import load_layout_from_json

logger = logging.getLogger(__name__)

SLICE_MIN_HEIGHT_PX = 24
TITLE_SLICE_TOP_PAD = 6
SLICE_BOTTOM_PAD = 16
# 忽略版面误检的极小框，避免末段被钉在页底小污点
SLICE_MIN_CONTENT_BOX_AREA = 1200
SLICE_TRIM_WHITE_THRESHOLD = 248
SLICE_TRIM_MIN_INK_RATIO = 0.002
TITLE_LABEL = "paragraph_title"
# 页底裁切只参考页脚/页码，不能把页眉的 y 算进去
FOOTER_LIKE_LABELS = frozenset({"footer", "number", "footnote", "seal"})
# 两标题之间版面框与间隙带纵向重叠比例超过此阈值，视为「有内容」
CONTENT_BAND_OVERLAP_MIN = 0.25


def title_sort_key(page_index: int, bbox: list[int]) -> int:
    return page_index * 100_000 + int(bbox[1])


def make_title_id(page_index: int, seq_on_page: int) -> str:
    return f"t_p{page_index:03d}_{seq_on_page:02d}"


def collect_title_boxes_from_layout(
    layout_dir: Path,
    page_index: int,
    render_path: Path,
) -> list[dict[str, Any]]:
    json_path = layout_dir / f"res_page_{page_index}.json"
    if not json_path.is_file():
        return []
    img = cv2.imread(str(render_path))
    if img is None:
        return []
    h, w = img.shape[:2]
    boxes = load_layout_from_json(json_path, w, h)
    titles = [b for b in boxes if b["label"] == TITLE_LABEL]
    titles.sort(key=lambda b: (b["box"][1], b["box"][0]))
    return titles


def page_x_bounds(page_bgr: np.ndarray, layout_dir: Path, page_index: int) -> tuple[int, int]:
    h, w = page_bgr.shape[:2]
    margin = int(w * PAGE_X_MARGIN_RATIO)
    json_path = layout_dir / f"res_page_{page_index}.json"
    if not json_path.is_file():
        return margin, w - margin
    boxes = load_layout_from_json(json_path, w, h)
    xs1, xs2 = [], []
    for b in boxes:
        if b["label"] in NOISE_LABELS or b["label"] == TITLE_LABEL:
            continue
        xs1.append(b["box"][0])
        xs2.append(b["box"][2])
    if not xs1:
        return margin, w - margin
    return max(0, min(xs1) - 8), min(w, max(xs2) + 8)


def _mask_page_noise_regions(
    page_bgr: np.ndarray,
    layout_dir: Path,
    page_index: int,
) -> np.ndarray:
    """按版面框将页眉、页脚、页码等区域涂白（与 band 流程一致）。"""
    h, w = page_bgr.shape[:2]
    json_path = layout_dir / f"res_page_{page_index}.json"
    if not json_path.is_file():
        return page_bgr
    boxes = load_layout_from_json(json_path, w, h)
    masked = page_bgr.copy()
    for b in boxes:
        if b["label"] not in NOISE_LABELS:
            continue
        x1, y1, x2, y2 = b["box"]
        cv2.rectangle(masked, (x1, y1), (x2, y2), (255, 255, 255), -1)
    return masked


def _y_content_bottom(page_bgr: np.ndarray, layout_dir: Path, page_index: int) -> int:
    """页面正文下边界：页脚/页码之上，忽略页眉（此前误用 min 噪声框 y1 导致裁到页顶）。"""
    h, w = page_bgr.shape[:2]
    json_path = layout_dir / f"res_page_{page_index}.json"
    bottom = h - int(h * PAGE_X_MARGIN_RATIO)
    if not json_path.is_file():
        return bottom
    boxes = load_layout_from_json(json_path, w, h)
    for b in boxes:
        if b["label"] in FOOTER_LIKE_LABELS:
            bottom = min(bottom, b["box"][1])
    return max(bottom, 0)


def _content_box_area(box: list[int]) -> int:
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])


def _y_layout_content_bottom(
    boxes: list[dict[str, Any]],
    ya: int,
    y_cap: int,
    title_bottom_y: int,
) -> int:
    """切片带 [ya, y_cap) 内版面正文的实际下沿（不含页脚）。"""
    extent = ya
    for b in boxes:
        if not _is_content_label(b["label"]):
            continue
        box = b["box"]
        if _content_box_area(box) < SLICE_MIN_CONTENT_BOX_AREA:
            continue
        y1, y2 = box[1], box[3]
        if y2 <= ya or y1 >= y_cap:
            continue
        extent = max(extent, y2)
    if extent <= ya:
        extent = max(extent, title_bottom_y)
    return min(y_cap, extent + SLICE_BOTTOM_PAD)


def _trim_trailing_blank_rows(strip: np.ndarray) -> np.ndarray:
    """裁掉条带底部大面积留白（末页/续页常见）。"""
    if strip.size == 0:
        return strip
    h, w = strip.shape[:2]
    if h <= SLICE_MIN_HEIGHT_PX:
        return strip
    gray = cv2.cvtColor(strip, cv2.COLOR_BGR2GRAY)
    min_ink = max(4, int(w * SLICE_TRIM_MIN_INK_RATIO))
    last_ink = -1
    for y in range(h - 1, -1, -1):
        if int(np.sum(gray[y] < SLICE_TRIM_WHITE_THRESHOLD)) >= min_ink:
            last_ink = y
            break
    if last_ink < 0:
        return strip
    yb = min(h, last_ink + 1 + SLICE_BOTTOM_PAD)
    yb = max(yb, SLICE_MIN_HEIGHT_PX)
    if yb < h:
        return strip[:yb].copy()
    return strip


def _page_vertical_band(
    pidx: int,
    *,
    start_page: int,
    end_page: int,
    has_next_title: bool,
    y_start: int,
    y_end_next: int | None,
    page_h: int,
    content_bottom: int,
) -> tuple[int, int] | None:
    """计算单页在切片中的 [ya, yb)；跨页/末段/仅一页分支统一在此。"""
    if pidx < start_page or pidx > end_page:
        return None

    if start_page == end_page:
        ya = y_start
        yb = y_end_next if has_next_title and y_end_next is not None else content_bottom
        return int(ya), int(yb)

    if pidx == start_page:
        return int(y_start), int(content_bottom)

    if pidx == end_page:
        ya = 0
        yb = y_end_next if has_next_title and y_end_next is not None else content_bottom
        return int(ya), int(yb)

    return 0, int(content_bottom)


def _load_page_layout_boxes(
    layout_dir: Path,
    page_index: int,
    render_dir: Path,
    cache: dict[int, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    if page_index in cache:
        return cache[page_index]
    render_path = render_dir / f"page_{page_index:04d}.jpg"
    img = cv2.imread(str(render_path))
    if img is None:
        cache[page_index] = []
        return []
    h, w = img.shape[:2]
    json_path = layout_dir / f"res_page_{page_index}.json"
    if not json_path.is_file():
        cache[page_index] = []
        return []
    boxes = load_layout_from_json(json_path, w, h)
    cache[page_index] = boxes
    return boxes


def _is_content_label(label: str) -> bool:
    """正文/图表/公式等；排除页眉页脚与标题。"""
    return label not in NOISE_LABELS and label != TITLE_LABEL


def _vertical_overlap_ratio(box: list[int], y1: int, y2: int) -> float:
    by1, by2 = box[1], box[3]
    inter = min(by2, y2) - max(by1, y1)
    if inter <= 0:
        return 0.0
    return inter / max(by2 - by1, 1)


def _page_has_content_in_band(
    boxes: list[dict[str, Any]],
    y_top: int,
    y_bottom: int,
) -> bool:
    """该页竖向带 [y_top, y_bottom] 内是否存在非标题类版面块。"""
    if y_bottom <= y_top:
        return False
    for b in boxes:
        if not _is_content_label(b["label"]):
            continue
        if _vertical_overlap_ratio(b["box"], y_top, y_bottom) >= CONTENT_BAND_OVERLAP_MIN:
            return True
    return False


def _has_content_between_titles(
    titles: list[TitleNode],
    index: int,
    *,
    layout_dir: Path,
    render_dir: Path,
    layout_cache: dict[int, list[dict[str, Any]]],
) -> bool:
    """
    判断 titles[index] 与 titles[index+1] 之间是否存在正文/图/表等（依据版面框，可跨页）。
    """
    if index + 1 >= len(titles):
        return False
    cur, nxt = titles[index], titles[index + 1]

    for pidx in range(cur.page_index, nxt.page_index + 1):
        boxes = _load_page_layout_boxes(layout_dir, pidx, render_dir, layout_cache)
        if not boxes:
            continue
        render_path = render_dir / f"page_{pidx:04d}.jpg"
        page = cv2.imread(str(render_path))
        page_h = page.shape[0] if page is not None else 99999

        if pidx == cur.page_index and pidx == nxt.page_index:
            y_top, y_bottom = cur.bbox[3], nxt.bbox[1]
        elif pidx == cur.page_index:
            y_top, y_bottom = cur.bbox[3], _y_content_bottom(page, layout_dir, pidx) if page is not None else page_h
        elif pidx == nxt.page_index:
            y_top, y_bottom = 0, nxt.bbox[1]
        else:
            y_top, y_bottom = 0, _y_content_bottom(page, layout_dir, pidx) if page is not None else page_h

        if _page_has_content_in_band(boxes, int(y_top), int(y_bottom)):
            return True
    return False


def _should_merge_with_next(
    titles: list[TitleNode],
    index: int,
    *,
    layout_dir: Path,
    render_dir: Path,
    layout_cache: dict[int, list[dict[str, Any]]],
) -> bool:
    """两标题之间无任何正文/图/表版面块 → 合并为一个切片。"""
    if index + 1 >= len(titles):
        return False
    return not _has_content_between_titles(
        titles, index, layout_dir=layout_dir, render_dir=render_dir, layout_cache=layout_cache,
    )


def compute_slice_groups(
    titles: list[TitleNode],
    *,
    layout_dir: Path,
    render_dir: Path,
) -> list[list[int]]:
    """
    将连续、中间无正文/图/表内容的标题合并为一组（如 4.2 紧接 4.2.1）。
    """
    layout_cache: dict[int, list[dict[str, Any]]] = {}
    groups: list[list[int]] = []
    i = 0
    n = len(titles)
    while i < n:
        group = [i]
        while i < n - 1 and _should_merge_with_next(
            titles, i, layout_dir=layout_dir, render_dir=render_dir, layout_cache=layout_cache,
        ):
            group.append(i + 1)
            i += 1
            logger.info(
                "合并标题（中间无正文）: 「%s」+「%s」",
                titles[group[-2]].raw_text,
                titles[group[-1]].raw_text,
            )
        groups.append(group)
        i += 1
    return groups


def _crop_horizontal_strip(
    page_bgr: np.ndarray,
    y1: int,
    y2: int,
    x1: int,
    x2: int,
) -> np.ndarray:
    h, w = page_bgr.shape[:2]
    y1 = max(0, min(y1, h))
    y2 = max(0, min(y2, h))
    if y2 <= y1:
        return page_bgr[0:0, 0:0]
    return page_bgr[y1:y2, x1:x2].copy()


@dataclass
class SlicePageBand:
    page_index: int
    ya: int
    yb: int
    x1: int
    x2: int


def serialize_page_band(band: SlicePageBand, *, dpi: int = 150) -> dict[str, Any]:
    """切片跨页坐标：一页一条。

    - ``box``：渲染页 JPEG 像素 xyxy（与 assets.box 同口径）
    - ``box_pdf_pt``：PDF 用户空间点（pt），原点左上，与 PyMuPDF page.rect 一致
      换算：pt = px * 72 / dpi（默认 dpi=150）
    """
    x1, y1, x2, y2 = int(band.x1), int(band.ya), int(band.x2), int(band.yb)
    scale = 72.0 / float(dpi or 150)
    pdf_box = [
        round(x1 * scale, 3),
        round(y1 * scale, 3),
        round(x2 * scale, 3),
        round(y2 * scale, 3),
    ]
    return {
        "page_index": int(band.page_index),
        "box": [x1, y1, x2, y2],
        "x": x1,
        "y": y1,
        "width": max(0, x2 - x1),
        "height": max(0, y2 - y1),
        "coordinate_space": "render_page_pixel_xyxy",
        "box_pdf_pt": pdf_box,
        "coordinate_space_pdf": "pdf_user_space_pt_xyxy_topleft",
    }


def iter_slice_page_bands(
    titles: list[TitleNode],
    group: list[int],
    next_title_index: int | None,
    *,
    render_dir: Path,
    layout_dir: Path,
    last_body_page: int,
    mask_noise: bool = True,
    layout_cache: dict[int, list[dict[str, Any]]] | None = None,
) -> list[SlicePageBand]:
    """计算切片组在各页上的竖向裁切带（与长图拼接一致）。"""
    nxt = titles[next_title_index] if next_title_index is not None else None
    y_start = min(titles[j].bbox[1] for j in group) - TITLE_SLICE_TOP_PAD
    start_page = min(titles[j].page_index for j in group)
    end_page = nxt.page_index if nxt else last_body_page
    y_end_next = int(nxt.bbox[1]) if nxt else None
    has_next_title = nxt is not None

    cache = layout_cache if layout_cache is not None else {}
    bands: list[SlicePageBand] = []

    for pidx in range(start_page, end_page + 1):
        render_path = render_dir / f"page_{pidx:04d}.jpg"
        page = cv2.imread(str(render_path))
        if page is None:
            continue
        if mask_noise:
            page = _mask_page_noise_regions(page, layout_dir, pidx)
        x1, x2 = page_x_bounds(page, layout_dir, pidx)
        content_bottom = _y_content_bottom(page, layout_dir, pidx)

        band = _page_vertical_band(
            pidx,
            start_page=start_page,
            end_page=end_page,
            has_next_title=has_next_title,
            y_start=int(y_start),
            y_end_next=y_end_next,
            page_h=page.shape[0],
            content_bottom=content_bottom,
        )
        if band is None:
            continue
        ya, yb = band

        boxes = _load_page_layout_boxes(layout_dir, pidx, render_dir, cache)
        title_bottom = max(
            (titles[j].bbox[3] for j in group if titles[j].page_index == pidx),
            default=ya,
        )
        layout_bottom = _y_layout_content_bottom(
            boxes, ya, content_bottom, title_bottom
        )
        yb = min(yb, max(ya + SLICE_MIN_HEIGHT_PX, layout_bottom))

        if yb > ya:
            bands.append(SlicePageBand(pidx, int(ya), int(yb), x1, x2))

    return bands


def extract_slice_image_for_group(
    titles: list[TitleNode],
    group: list[int],
    next_title_index: int | None,
    *,
    render_dir: Path,
    layout_dir: Path,
    last_body_page: int,
    mask_noise: bool = True,
    dpi: int = 150,
) -> tuple[np.ndarray, list[int], bool, list[dict[str, Any]]]:
    """
    从组内首个标题顶边到下一组标题顶边（含组内所有标题行）。

    返回 ``page_bands``：按页顺序的坐标带（跨页/跨多页各页各一条）。
    """
    anchor = titles[group[-1]]
    start_page = min(titles[j].page_index for j in group)

    strips: list[np.ndarray] = []
    pages_in_range: list[int] = []
    page_bands: list[dict[str, Any]] = []
    layout_cache: dict[int, list[dict[str, Any]]] = {}

    for band in iter_slice_page_bands(
        titles,
        group,
        next_title_index,
        render_dir=render_dir,
        layout_dir=layout_dir,
        last_body_page=last_body_page,
        mask_noise=mask_noise,
        layout_cache=layout_cache,
    ):
        render_path = render_dir / f"page_{band.page_index:04d}.jpg"
        page = cv2.imread(str(render_path))
        if page is None:
            continue
        if mask_noise:
            page = _mask_page_noise_regions(page, layout_dir, band.page_index)
        strip = _crop_horizontal_strip(page, band.ya, band.yb, band.x1, band.x2)
        strip = _trim_trailing_blank_rows(strip)
        if strip.size > 0:
            strips.append(strip)
            pages_in_range.append(band.page_index)
            # 高亮用裁切前 band（与拼图条带页对齐）；trim 只影响落盘长图高度
            page_bands.append(serialize_page_band(band, dpi=dpi))

    if not strips:
        return (
            np.zeros((0, 0, 3), dtype=np.uint8),
            pages_in_range or [start_page],
            True,
            page_bands,
        )

    if len(strips) == 1:
        img = strips[0]
    else:
        target_w = max(s.shape[1] for s in strips)
        aligned = []
        for s in strips:
            if s.shape[1] < target_w:
                pad = np.ones((s.shape[0], target_w - s.shape[1], 3), dtype=np.uint8) * 255
                s = np.hstack([s, pad])
            aligned.append(s)
        img = cv2.vconcat(aligned)

    empty = img.shape[0] < SLICE_MIN_HEIGHT_PX
    page_range = [min(pages_in_range), max(pages_in_range)] if pages_in_range else [anchor.page_index]
    return img, page_range, empty, page_bands


def build_slices(
    titles: list[TitleNode],
    *,
    render_dir: Path,
    layout_dir: Path,
    slices_dir: Path,
    slice_assets_dir: Path | None = None,
    last_body_page: int,
    mask_noise: bool = True,
    extract_assets: bool = True,
    dpi: int = 150,
) -> list[dict[str, Any]]:
    slices_dir.mkdir(parents=True, exist_ok=True)
    if extract_assets and slice_assets_dir is not None:
        slice_assets_dir.mkdir(parents=True, exist_ok=True)
    groups = compute_slice_groups(titles, layout_dir=layout_dir, render_dir=render_dir)
    manifest_slices: list[dict[str, Any]] = []

    logger.info("标题 %d 个 → 切片组 %d 个", len(titles), len(groups))

    for gi, group in enumerate(groups):
        anchor_idx = group[-1]
        anchor = titles[anchor_idx]
        next_idx = group[-1] + 1 if group[-1] + 1 < len(titles) else None

        img, page_range, content_empty, page_bands = extract_slice_image_for_group(
            titles,
            group,
            next_idx,
            render_dir=render_dir,
            layout_dir=layout_dir,
            last_body_page=last_body_page,
            mask_noise=mask_noise,
            dpi=dpi,
        )

        slice_id = f"s_{anchor.title_id}"
        rel_image = f"slices/{slice_id}.jpg"
        abs_path = slices_dir / f"{slice_id}.jpg"

        merged_ids = [titles[j].title_id for j in group]
        merged_raw = [titles[j].raw_text for j in group]

        if img.size > 0 and not content_empty:
            cv2.imwrite(str(abs_path), img)
            has_image = True
        else:
            has_image = False
            content_empty = True

        assets: list[dict[str, Any]] = []
        if extract_assets and slice_assets_dir is not None:
            from creat_md.slice_assets import extract_and_save_slice_assets

            assets = extract_and_save_slice_assets(
                titles,
                group,
                next_idx,
                render_dir=render_dir,
                layout_dir=layout_dir,
                last_body_page=last_body_page,
                slice_id=slice_id,
                assets_root=slice_assets_dir,
            )

        entry: dict[str, Any] = {
            "slice_id": slice_id,
            "title_id": anchor.title_id,
            "title_ids_merged": merged_ids if len(group) > 1 else [anchor.title_id],
            "raw_titles_merged": merged_raw if len(group) > 1 else [anchor.raw_text],
            "title_path": anchor.title_path,
            "level": anchor.level_in_tree,
            "section_key": anchor.section_key,
            "raw_title": anchor.raw_text,
            "page_range": page_range,
            # 跨页：[{page_index, box:[x1,y1,x2,y2], x,y,width,height}, ...] 按页序
            "page_bands": page_bands,
            "image": rel_image if has_image else None,
            "assets": assets,
            "asset_count": len(assets),
            "content_empty": content_empty,
            "merged_empty_parent": len(group) > 1,
            "audit_rules_status": "pending",
        }
        manifest_slices.append(entry)

    return manifest_slices
