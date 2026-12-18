"""PDF 光栅化与 layout 涂白（供 symbol 检测）。"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import numpy as np
from PIL import Image

logger = logging.getLogger(__name__)

DEFAULT_TARGET_DPI = 150
DEFAULT_MIN_DPI = 96
DEFAULT_MAX_LONG_SIDE_PX = 14_000
DEFAULT_MAX_TOTAL_PIXELS = 100_000_000
MIN_RASTER_SIDE_PX = 32


class RasterScaleError(RuntimeError):
    """PDF 页在像素上限内无法安全栅格化。"""


@dataclass(frozen=True)
class RasterPolicy:
    target_dpi: int = DEFAULT_TARGET_DPI
    min_dpi: int = DEFAULT_MIN_DPI
    max_long_side_px: int = DEFAULT_MAX_LONG_SIDE_PX
    max_total_pixels: int = DEFAULT_MAX_TOTAL_PIXELS


@dataclass(frozen=True)
class RasterScaleResult:
    scale: float
    effective_dpi: float
    target_dpi: int
    width_px: int
    height_px: int
    total_pixels: int
    capped_by: str
    below_min_dpi: bool


@dataclass(frozen=True)
class RasterizeResult:
    width_px: int
    height_px: int
    pdf_width_pt: float
    pdf_height_pt: float
    target_dpi: int
    effective_dpi: float
    total_pixels: int
    capped_by: str
    below_min_dpi: bool

    def as_stats(self) -> dict[str, Any]:
        return {
            "target_dpi": self.target_dpi,
            "effective_dpi": round(self.effective_dpi, 1),
            "width_px": self.width_px,
            "height_px": self.height_px,
            "total_pixels": self.total_pixels,
            "capped_by": self.capped_by,
            "below_min_dpi": self.below_min_dpi,
        }


def raster_policy_from_mapping(
    raster: Mapping[str, Any] | None,
    *,
    defaults: RasterPolicy | None = None,
) -> RasterPolicy:
    base = defaults or RasterPolicy()
    data = dict(raster or {})
    return RasterPolicy(
        target_dpi=int(data.get("dpi") or base.target_dpi),
        min_dpi=int(data.get("min_dpi") or base.min_dpi),
        max_long_side_px=int(data.get("max_long_side_px") or base.max_long_side_px),
        max_total_pixels=int(data.get("max_total_pixels") or base.max_total_pixels),
    )


def resolve_raster_scale(
    pdf_width_pt: float,
    pdf_height_pt: float,
    *,
    policy: RasterPolicy,
) -> RasterScaleResult:
    """按 PDF 页尺寸计算栅格化 scale（px/pt）与 effective DPI。

    安全上限（长边、总像素）优先于 min_dpi；低于 min_dpi 时仍返回结果并由调用方告警。
    """
    if pdf_width_pt <= 0 or pdf_height_pt <= 0:
        raise ValueError(f"PDF 页尺寸无效: {pdf_width_pt}x{pdf_height_pt} pt")

    target_scale = policy.target_dpi / 72.0
    long_pt = max(pdf_width_pt, pdf_height_pt)
    area_pt = pdf_width_pt * pdf_height_pt

    scale_long = policy.max_long_side_px / long_pt
    scale_pixels = (policy.max_total_pixels / area_pt) ** 0.5
    scale = min(target_scale, scale_long, scale_pixels)

    candidates = {
        "target": target_scale,
        "long_side": scale_long,
        "total_pixels": scale_pixels,
    }
    capped_by = min(candidates, key=candidates.get)

    width_px, height_px, total_pixels = _pixel_size(pdf_width_pt, pdf_height_pt, scale)
    for _ in range(8):
        if total_pixels <= policy.max_total_pixels:
            break
        scale *= 0.99
        width_px, height_px, total_pixels = _pixel_size(pdf_width_pt, pdf_height_pt, scale)

    if (
        total_pixels > policy.max_total_pixels
        or scale <= 0
        or width_px < MIN_RASTER_SIDE_PX
        or height_px < MIN_RASTER_SIDE_PX
    ):
        raise RasterScaleError(
            f"PDF 页 {pdf_width_pt:.0f}x{pdf_height_pt:.0f} pt 无法在 "
            f"max_total_pixels={policy.max_total_pixels}、"
            f"max_long_side_px={policy.max_long_side_px} 内安全栅格化"
        )

    effective_dpi = scale * 72.0
    below_min_dpi = effective_dpi + 1e-6 < float(policy.min_dpi)
    if below_min_dpi:
        logger.warning(
            "栅格化 effective_dpi=%.1f 低于 min_dpi=%d（页=%.0fx%.0f pt，cap=%s）",
            effective_dpi,
            policy.min_dpi,
            pdf_width_pt,
            pdf_height_pt,
            capped_by,
        )

    return RasterScaleResult(
        scale=scale,
        effective_dpi=effective_dpi,
        target_dpi=policy.target_dpi,
        width_px=width_px,
        height_px=height_px,
        total_pixels=total_pixels,
        capped_by=capped_by,
        below_min_dpi=below_min_dpi,
    )


def _pixel_size(pdf_width_pt: float, pdf_height_pt: float, scale: float) -> tuple[int, int, int]:
    width_px = max(1, int(round(pdf_width_pt * scale)))
    height_px = max(1, int(round(pdf_height_pt * scale)))
    return width_px, height_px, width_px * height_px


def rasterize_pdf_page(
    pdf_path: Path,
    page_index_0: int,
    out_png: Path,
    *,
    dpi: int | None = None,
    policy: RasterPolicy | None = None,
) -> RasterizeResult:
    import fitz

    out_png.parent.mkdir(parents=True, exist_ok=True)
    if policy is None:
        policy = RasterPolicy(target_dpi=int(dpi or DEFAULT_TARGET_DPI))
    elif dpi is not None:
        policy = RasterPolicy(
            target_dpi=int(dpi),
            min_dpi=policy.min_dpi,
            max_long_side_px=policy.max_long_side_px,
            max_total_pixels=policy.max_total_pixels,
        )

    doc = fitz.open(pdf_path)
    try:
        page = doc.load_page(page_index_0)
        pdf_w, pdf_h = float(page.rect.width), float(page.rect.height)
        scale_result = resolve_raster_scale(pdf_w, pdf_h, policy=policy)
        if scale_result.effective_dpi + 1e-6 < scale_result.target_dpi:
            logger.info(
                "PDF 栅格化 DPI 调整 %d -> %.1f（%dx%d px，cap=%s）",
                scale_result.target_dpi,
                scale_result.effective_dpi,
                scale_result.width_px,
                scale_result.height_px,
                scale_result.capped_by,
            )
        mat = fitz.Matrix(scale_result.scale, scale_result.scale)
        pix = page.get_pixmap(matrix=mat, alpha=False)
        pix.save(str(out_png))
        return RasterizeResult(
            width_px=int(pix.width),
            height_px=int(pix.height),
            pdf_width_pt=pdf_w,
            pdf_height_pt=pdf_h,
            target_dpi=scale_result.target_dpi,
            effective_dpi=scale_result.effective_dpi,
            total_pixels=int(pix.width) * int(pix.height),
            capped_by=scale_result.capped_by,
            below_min_dpi=scale_result.below_min_dpi,
        )
    finally:
        doc.close()


def pdf_page_count(pdf_path: Path) -> int:
    import fitz

    doc = fitz.open(pdf_path)
    try:
        return doc.page_count
    finally:
        doc.close()


def apply_drawing_mask(
    src_png: Path,
    dst_png: Path,
    layout_dets: list,
    *,
    drawing_class: str = "drawing",
    conf_min: float = 0.0,
) -> None:
    img = Image.open(src_png).convert("RGB")
    arr = np.asarray(img).copy()
    h, w = arr.shape[:2]
    roi = np.zeros((h, w), dtype=bool)
    dc = drawing_class.strip().lower()
    for det in layout_dets:
        if float(det.get("confidence") or 0) < conf_min:
            continue
        label = str(det.get("label") or det.get("class_name") or "").strip().lower()
        if label != dc:
            continue
        bbox = det.get("bbox") or det.get("xyxy") or []
        if len(bbox) < 4:
            continue
        x1, y1, x2, y2 = map(float, bbox[:4])
        ix1 = max(0, int(round(min(x1, x2))))
        iy1 = max(0, int(round(min(y1, y2))))
        ix2 = min(w, int(round(max(x1, x2))))
        iy2 = min(h, int(round(max(y1, y2))))
        if ix2 > ix1 and iy2 > iy1:
            roi[iy1:iy2, ix1:ix2] = True
    if roi.any():
        arr[~roi] = 255
    Image.fromarray(arr).save(dst_png, format="PNG")
