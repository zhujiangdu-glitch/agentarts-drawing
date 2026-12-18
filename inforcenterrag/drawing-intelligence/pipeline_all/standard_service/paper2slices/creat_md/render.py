from __future__ import annotations

import logging
from pathlib import Path

import fitz

logger = logging.getLogger(__name__)


def render_pdf_pages(
    pdf_path: Path,
    work_dir: Path,
    *,
    dpi: int = 150,
) -> list[tuple[int, Path]]:
    work_dir.mkdir(parents=True, exist_ok=True)
    doc = fitz.open(pdf_path)
    scale = dpi / 72.0
    matrix = fitz.Matrix(scale, scale)
    page_images: list[tuple[int, Path]] = []

    for page_idx in range(len(doc)):
        pix = doc[page_idx].get_pixmap(matrix=matrix, alpha=False)
        img_path = work_dir / f"page_{page_idx:04d}.jpg"
        pix.save(img_path)
        page_images.append((page_idx, img_path))
        logger.info("渲染页 %d/%d → %s", page_idx + 1, len(doc), img_path.name)

    doc.close()
    return page_images
