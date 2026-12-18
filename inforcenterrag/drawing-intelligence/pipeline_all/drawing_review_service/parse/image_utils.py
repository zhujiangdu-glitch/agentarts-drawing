"""图纸光栅图归一化（解除 PIL 大图限制并按需缩小）。"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Tuple

from PIL import Image

logger = logging.getLogger(__name__)

Image.MAX_IMAGE_PIXELS = None

DEFAULT_MAX_SIDE_PX = 10_000
DEFAULT_MAX_PIXELS = 80_000_000
DEFAULT_PDF_DPI = 200


def compute_fit_size(
    width: int,
    height: int,
    *,
    max_side: int = DEFAULT_MAX_SIDE_PX,
    max_pixels: int = DEFAULT_MAX_PIXELS,
) -> Tuple[int, int]:
    w, h = max(1, int(width)), max(1, int(height))
    if w * h <= max_pixels and max(w, h) <= max_side:
        return w, h
    scale = min(max_side / max(w, h), (max_pixels / (w * h)) ** 0.5)
    return max(1, int(w * scale)), max(1, int(h * scale))


def fit_pdf_render_dpi(
    page_width_pt: float,
    page_height_pt: float,
    *,
    dpi: int = DEFAULT_PDF_DPI,
    max_side: int = DEFAULT_MAX_SIDE_PX,
    max_pixels: int = DEFAULT_MAX_PIXELS,
) -> int:
    w_px = page_width_pt / 72.0 * dpi
    h_px = page_height_pt / 72.0 * dpi
    nw, nh = compute_fit_size(int(w_px), int(h_px), max_side=max_side, max_pixels=max_pixels)
    if int(w_px) <= 0 or int(h_px) <= 0:
        return dpi
    scale = min(nw / w_px, nh / h_px)
    return max(72, min(dpi, int(dpi * scale)))


def normalize_raster_image(
    src_path: str | Path,
    dest_path: str | Path | None = None,
    *,
    max_side: int = DEFAULT_MAX_SIDE_PX,
    max_pixels: int = DEFAULT_MAX_PIXELS,
) -> str:
    src = Path(src_path).expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(f"图像不存在: {src}")

    with Image.open(src) as im:
        im = im.convert("RGB")
        w, h = im.size
        nw, nh = compute_fit_size(w, h, max_side=max_side, max_pixels=max_pixels)
        need_resize = (nw, nh) != (w, h)
        dest = Path(dest_path).expanduser().resolve() if dest_path else None

        if not need_resize and dest is None:
            return str(src)

        if dest is None:
            dest = src.with_name(f"{src.stem}_normalized.png")
        dest.parent.mkdir(parents=True, exist_ok=True)

        if need_resize:
            logger.info(
                "图像归一化 %s: %dx%d (%d px) -> %dx%d (%d px)",
                src.name,
                w,
                h,
                w * h,
                nw,
                nh,
                nw * nh,
            )
            im = im.resize((nw, nh), Image.Resampling.LANCZOS)
        elif dest.resolve() == src.resolve():
            return str(src)

        im.save(dest, format="PNG", optimize=True)
        return str(dest)


def save_bbox_crop(
    image_path: str,
    bbox: list[float],
    out_path: Path,
    *,
    padding: int = 6,
) -> str:
    img = Image.open(image_path).convert("RGB")
    w, h = img.size
    x1 = max(0, int(bbox[0]) - padding)
    y1 = max(0, int(bbox[1]) - padding)
    x2 = min(w, int(bbox[2]) + padding)
    y2 = min(h, int(bbox[3]) + padding)
    if x2 <= x1 or y2 <= y1:
        return ""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.crop((x1, y1, x2, y2)).save(out_path)
    return str(out_path.resolve())
