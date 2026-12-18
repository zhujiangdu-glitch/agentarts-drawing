"""输入文件解析：图像或 PDF（单页/多页）→ 光栅页面列表。"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

import fitz

from drawing_review_service.parse.image_utils import (
    DEFAULT_PDF_DPI,
    fit_pdf_render_dpi,
    normalize_raster_image,
)

logger = logging.getLogger(__name__)

IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"})
CAD_SOURCE_EXTENSIONS = frozenset({".dwg", ".prt"})


@dataclass(frozen=True)
class ResolvedPage:
    raster_path: str
    source_path: str
    page_index_0: int
    total_pages: int
    is_pdf: bool
    media_type: str = "image"

    @property
    def page_1based(self) -> int:
        return self.page_index_0 + 1


def is_pdf_path(path: str | Path) -> bool:
    return Path(path).suffix.lower() == ".pdf"


def is_image_path(path: str | Path) -> bool:
    return Path(path).suffix.lower() in IMAGE_EXTENSIONS


def is_cad_source_path(path: str | Path) -> bool:
    return Path(path).suffix.lower() in CAD_SOURCE_EXTENSIONS


def is_dwg_path(path: str | Path) -> bool:
    return Path(path).suffix.lower() == ".dwg"


def pdf_page_count(pdf_path: str | Path) -> int:
    doc = fitz.open(str(pdf_path))
    try:
        return len(doc)
    finally:
        doc.close()


def parse_pages_spec(pages_spec: Optional[str], total: int) -> List[int]:
    """解析页码规格，返回 0-based 页索引列表。"""
    if total <= 0:
        return []
    raw = (pages_spec or "1").strip().lower()
    if raw in ("all", "*"):
        return list(range(total))
    out_1based: List[int] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            lo, hi = int(a.strip()), int(b.strip())
            if lo > hi:
                lo, hi = hi, lo
            for p in range(lo, hi + 1):
                out_1based.append(p)
        else:
            out_1based.append(int(part))
    seen = set()
    zero_based: List[int] = []
    for p1 in sorted(out_1based):
        if p1 < 1 or p1 > total:
            raise ValueError(f"页码超出范围: {p1}（共 {total} 页）")
        i0 = p1 - 1
        if i0 not in seen:
            seen.add(i0)
            zero_based.append(i0)
    return zero_based


def rasterize_pdf_page(
    pdf_path: str | Path,
    page_index_0: int,
    out_path: str | Path,
    *,
    dpi: int = DEFAULT_PDF_DPI,
) -> str:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open(str(pdf_path))
    try:
        if page_index_0 < 0 or page_index_0 >= len(doc):
            raise ValueError(f"页码越界: {page_index_0 + 1}（共 {len(doc)} 页）")
        page = doc[page_index_0]
        rect = page.rect
        render_dpi = fit_pdf_render_dpi(rect.width, rect.height, dpi=dpi)
        if render_dpi != dpi:
            logger.info("PDF 光栅化 DPI 调整 %d -> %d（避免超大图）", dpi, render_dpi)
        pix = page.get_pixmap(dpi=render_dpi)
        pix.save(str(out_path))
        return normalize_raster_image(out_path, out_path)
    finally:
        doc.close()


def inspect_media(path: str | Path) -> dict:
    """检测输入媒体类型与页数。"""
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise FileNotFoundError(f"文件不存在: {p}")
    if is_pdf_path(p):
        n = pdf_page_count(p)
        return {"media_type": "pdf", "page_count": n, "filename": p.name, "path": str(p)}
    if is_image_path(p):
        return {"media_type": "image", "page_count": 1, "filename": p.name, "path": str(p)}
    if is_cad_source_path(p):
        fmt = p.suffix.lstrip(".").lower()
        return {"media_type": fmt, "page_count": 1, "filename": p.name, "path": str(p)}
    raise ValueError(
        f"不支持的文件类型: {p.suffix}（支持 PDF、{sorted(CAD_SOURCE_EXTENSIONS)} 与 {sorted(IMAGE_EXTENSIONS)}）"
    )


def resolve_pages(
    source_path: str | Path,
    work_dir: str | Path,
    *,
    pages_spec: Optional[str] = None,
) -> List[ResolvedPage]:
    """将输入文件展开为待处理的光栅页面列表。"""
    src = Path(source_path).expanduser().resolve()
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)

    if is_image_path(src):
        out_png = work / "pages" / "page_001of001.png"
        raster = normalize_raster_image(src, out_png)
        return [
            ResolvedPage(
                raster_path=raster,
                source_path=str(src),
                page_index_0=0,
                total_pages=1,
                is_pdf=False,
                media_type="image",
            )
        ]

    if is_cad_source_path(src):
        fmt = src.suffix.lstrip(".").lower()
        return [
            ResolvedPage(
                raster_path=str(src),
                source_path=str(src),
                page_index_0=0,
                total_pages=1,
                is_pdf=False,
                media_type=fmt,
            )
        ]

    if is_pdf_path(src):
        total = pdf_page_count(src)
        indices = parse_pages_spec(pages_spec, total)
        pages: List[ResolvedPage] = []
        for i0 in indices:
            out_png = work / "pages" / f"page_{i0 + 1:03d}of{total:03d}.png"
            raster = rasterize_pdf_page(src, i0, out_png)
            pages.append(
                ResolvedPage(
                    raster_path=raster,
                    source_path=str(src),
                    page_index_0=i0,
                    total_pages=total,
                    is_pdf=True,
                    media_type="pdf",
                )
            )
        return pages

    raise ValueError(f"不支持的文件类型: {src.suffix}")
