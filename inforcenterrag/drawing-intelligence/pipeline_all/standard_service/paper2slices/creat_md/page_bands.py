from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from creat_md.config import (
    ASSET_CROP_PAD_PX,
    BAND_Y_PAD_PX,
    CAPTION_LABELS,
    FIGURE_LABELS,
    NOISE_LABELS,
    PAGE_X_MARGIN_RATIO,
    TEXT_BAND_LABELS,
    Phase1Config,
)
from creat_md.layout_utils import (
    caption_position_ok,
    clamp_box,
    merge_boxes,
    parse_layout_boxes,
    suppress_nested_boxes,
)

logger = logging.getLogger(__name__)


@dataclass
class FigureAsset:
    asset_id: str
    label: str
    box: list[int]
    crop_path: str
    rel_path: str
    caption: str
    order: float  # 用于阅读顺序（y1）


@dataclass
class TextBand:
    band_index: int
    y_range: tuple[int, int]
    crop_path: str
    text_box_count: int


@dataclass
class PagePlan:
    page_index: int
    image_path: str
    bands: list[TextBand] = field(default_factory=list)
    figures: list[FigureAsset] = field(default_factory=list)
    stream: list[dict[str, Any]] = field(default_factory=list)


def build_page_plan(
    page_index: int,
    image_path: Path,
    layout_boxes: list[dict[str, Any]],
    assets_dir: Path,
    work_dir: Path,
    *,
    cfg: Phase1Config,
) -> PagePlan:
    img_bgr = cv2.imread(str(image_path))
    if img_bgr is None:
        raise FileNotFoundError(f"无法读取页面图片: {image_path}")
    h_img, w_img = img_bgr.shape[:2]

    figures_raw: list[tuple[str, list[int]]] = []
    captions_raw: list[tuple[str, list[int]]] = []
    text_boxes: list[list[int]] = []

    for item in layout_boxes:
        label = item["label"]
        box = item["box"]
        if label in NOISE_LABELS:
            continue
        if label in FIGURE_LABELS:
            figures_raw.append((label, box))
        elif label in CAPTION_LABELS:
            captions_raw.append((label, box))
        elif label in TEXT_BAND_LABELS:
            text_boxes.append(box)

    figures_raw = suppress_nested_boxes(figures_raw, cfg.nested_containment_min)
    figures_raw = _apply_caption_unions(figures_raw, captions_raw)

    masked = img_bgr.copy()
    x_margin = int(w_img * PAGE_X_MARGIN_RATIO)

    for label, box in figures_raw:
        x1, y1, x2, y2 = box
        cv2.rectangle(masked, (x1, y1), (x2, y2), (255, 255, 255), -1)

    for item in layout_boxes:
        if item["label"] in NOISE_LABELS:
            x1, y1, x2, y2 = item["box"]
            cv2.rectangle(masked, (x1, y1), (x2, y2), (255, 255, 255), -1)

    assets_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    figure_assets: list[FigureAsset] = []
    for fi, (flabel, fbox) in enumerate(figures_raw):
        pad = ASSET_CROP_PAD_PX
        crop_box = clamp_box(
            [fbox[0] - pad, fbox[1] - pad, fbox[2] + pad, fbox[3] + pad],
            w_img,
            h_img,
        )
        if not crop_box:
            continue
        asset_id = f"p{page_index:03d}_{flabel}_{fi:02d}"
        fname = f"{asset_id}.jpg"
        abs_path = assets_dir / fname
        rel_path = f"assets/{fname}"
        x1, y1, x2, y2 = crop_box
        cv2.imwrite(str(abs_path), img_bgr[y1:y2, x1:x2])
        cap = _caption_for_figure(fi, flabel, captions_raw, figures_raw)
        figure_assets.append(
            FigureAsset(
                asset_id=asset_id,
                label=flabel,
                box=fbox,
                crop_path=str(abs_path),
                rel_path=rel_path,
                caption=cap,
                order=float(fbox[1]),
            )
        )

    # 竖向 band：以图/表分界
    dividers = sorted([f.box[1] for f in figure_assets] + [f.box[3] for f in figure_assets])
    unique_y: list[int] = []
    for y in [0] + dividers + [h_img]:
        yi = int(max(0, min(y, h_img)))
        if not unique_y or abs(unique_y[-1] - yi) > 5:
            unique_y.append(yi)
    if unique_y[-1] != h_img:
        unique_y.append(h_img)

    bands: list[TextBand] = []
    band_idx = 0
    stream: list[dict[str, Any]] = []
    fig_by_y = sorted(figure_assets, key=lambda f: f.order)

    y_segments: list[tuple[int, int]] = []
    if not figure_assets:
        y_segments = [(0, h_img)]
    else:
        bounds = sorted(figure_assets, key=lambda f: f.box[1])
        cur = 0
        for fig in bounds:
            ya, yb = cur, fig.box[1]
            if yb - ya >= 12:
                y_segments.append((ya, yb))
            cur = max(cur, fig.box[3])
        if h_img - cur >= 12:
            y_segments.append((cur, h_img))

    if not y_segments:
        y_segments = [(0, h_img)]

    for ya, yb in y_segments:
        # 区间内是否含 text
        count = sum(
            1 for tb in text_boxes
            if box_vertical_overlap(tb, ya, yb) >= 0.35
        )
        if count == 0 and figure_assets:
            # 可能纯空白间隙
            if yb - ya < 30:
                continue

        y1 = max(0, ya - BAND_Y_PAD_PX)
        y2 = min(h_img, yb + BAND_Y_PAD_PX)
        crop = masked[y1:y2, x_margin : w_img - x_margin]
        if crop.size == 0:
            continue
        band_path = work_dir / f"p{page_index:03d}_band{band_idx:02d}.jpg"
        cv2.imwrite(str(band_path), crop)
        bands.append(
            TextBand(
                band_index=band_idx,
                y_range=(y1, y2),
                crop_path=str(band_path),
                text_box_count=count,
            )
        )
        stream.append({"kind": "band", "order": float(y1), "band_index": band_idx})
        band_idx += 1

    for fig in fig_by_y:
        stream.append({
            "kind": "figure",
            "order": fig.order,
            "asset_id": fig.asset_id,
            "rel_path": fig.rel_path,
            "caption": fig.caption,
            "label": fig.label,
        })

    stream.sort(key=lambda x: x["order"])

    return PagePlan(
        page_index=page_index,
        image_path=str(image_path),
        bands=bands,
        figures=figure_assets,
        stream=stream,
    )


def box_vertical_overlap(box: list[int], y1: float, y2: float) -> float:
    by1, by2 = box[1], box[3]
    inter = min(by2, y2) - max(by1, y1)
    if inter <= 0:
        return 0.0
    return inter / max(by2 - by1, 1)


def _apply_caption_unions(
    figures: list[tuple[str, list[int]]],
    captions: list[tuple[str, list[int]]],
) -> list[tuple[str, list[int]]]:
    if not figures or not captions:
        return figures
    figs = [list(x) for x in figures]
    for cap_label, cap_box in captions:
        if not caption_position_ok(cap_label, cap_box, [(t, b) for t, b in figs]):
            continue
        if cap_label == "figure_title":
            indices = [i for i, (t, _) in enumerate(figs) if t in ("image", "chart")]
        else:
            indices = [i for i, (t, _) in enumerate(figs) if t == "table"]
        if not indices:
            continue

        def score(i: int) -> float:
            fb = figs[i][1]
            return abs(fb[1] - cap_box[3]) + abs(cap_box[1] - fb[3])

        bi = min(indices, key=score)
        figs[bi][1] = merge_boxes([figs[bi][1], cap_box])
    return [(t, b) for t, b in figs]


def _caption_for_figure(
    fig_index: int,
    fig_label: str,
    captions: list[tuple[str, list[int]]],
    figures: list[tuple[str, list[int]]],
) -> str:
    if fig_index >= len(figures):
        return f"{fig_label}_{fig_index + 1}"
    _, fbox = figures[fig_index]
    for cap_label, cap_box in captions:
        if not caption_position_ok(cap_label, cap_box, figures):
            continue
        if cap_label == "figure_title" and fig_label not in ("image", "chart"):
            continue
        if cap_label == "table_title" and fig_label != "table":
            continue
        if h_overlap_simple(cap_box, fbox) < 0.15:
            continue
        kind = "图" if fig_label in ("image", "chart") else "表"
        return f"{kind}_{fig_index + 1}"
    kind = "图" if fig_label in ("image", "chart") else "表"
    return f"{kind}_{fig_index + 1}"


def h_overlap_simple(a: list[int], b: list[int]) -> float:
    inter = min(a[2], b[2]) - max(a[0], b[0])
    if inter <= 0:
        return 0.0
    return inter / max(min(a[2] - a[0], b[2] - b[0]), 1)


def load_layout_from_json(json_path: Path, img_w: int, img_h: int) -> list[dict[str, Any]]:
    data = json.loads(json_path.read_text(encoding="utf-8"))
    return parse_layout_boxes(data, img_w, img_h)


def run_layout_predict(image_path: Path, model_name: str) -> list[dict[str, Any]]:
    from creat_md.layout_engine import predict_layout_boxes

    return predict_layout_boxes(image_path, model_name)
