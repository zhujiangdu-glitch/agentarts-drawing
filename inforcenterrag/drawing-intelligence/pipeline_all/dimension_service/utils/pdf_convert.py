"""PDF 转栅格图。

工程图常以 PDF 交付，识别 pipeline 仅接受图片输入，本模块在 API 层将 PDF 各页渲染为 PNG。
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Sequence

from dimension_service.dwg_drawing.raster import RasterPolicy, resolve_raster_scale, raster_policy_from_mapping

_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}


def is_pdf_path(path: str | Path) -> bool:
    """判断路径是否为 PDF 文件（扩展名或文件头 ``%PDF-``）。"""
    p = Path(path)
    if p.suffix.lower() == ".pdf":
        return True
    try:
        with p.open("rb") as f:
            return f.read(5).startswith(b"%PDF-")
    except OSError:
        return False


def guess_upload_suffix(filename: str, content: bytes) -> str:
    """根据文件名与内容推断上传文件扩展名。"""
    ext = Path(filename or "").suffix.lower()
    if content[:5].startswith(b"%PDF-"):
        return ".pdf"
    if ext in _IMAGE_SUFFIXES or ext == ".pdf":
        return ext or ".png"
    return ext or ".png"


def is_image_path(path: str | Path) -> bool:
    """判断路径是否为支持的图片格式。"""
    return Path(path).suffix.lower() in _IMAGE_SUFFIXES


def pdf_to_images(
    pdf_path: str | Path,
    out_dir: str | Path,
    *,
    dpi: int = 300,
    pages: Optional[Sequence[int]] = None,
    policy: RasterPolicy | None = None,
) -> List[Path]:
    """将 PDF 指定页渲染为 PNG 图片。

    Args:
        pdf_path: PDF 文件路径。
        out_dir: 输出目录，不存在时自动创建。
        dpi: 目标渲染 DPI；``policy`` 未给时用于构造 ``RasterPolicy.target_dpi``。
        pages: 要转换的页码列表（**从 1 开始**）；``None`` 表示全部页面。
        policy: 动态栅格化策略；未给时仅使用 ``dpi`` 作为 target_dpi。

    Returns:
        按页码顺序排列的 PNG 路径列表。

    Raises:
        FileNotFoundError: PDF 不存在。
        ValueError: 页码非法或 PDF 无有效页。
        ImportError: 未安装 PyMuPDF（``pip install pymupdf``）。
    """
    try:
        import fitz  # PyMuPDF
    except ImportError as e:
        raise ImportError("PDF 转换需要 PyMuPDF，请执行: pip install pymupdf") from e

    pdf_path = Path(pdf_path).expanduser().resolve()
    if not pdf_path.is_file():
        raise FileNotFoundError(f"PDF 不存在: {pdf_path}")

    out_dir = Path(out_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    raster_policy = policy or RasterPolicy(target_dpi=int(dpi))

    doc = fitz.open(pdf_path)
    try:
        total = doc.page_count
        if total == 0:
            raise ValueError(f"PDF 无有效页面: {pdf_path}")

        if pages is None:
            page_indices = list(range(total))
        else:
            page_indices = []
            for p in pages:
                if p < 1 or p > total:
                    raise ValueError(f"页码 {p} 超出范围（PDF 共 {total} 页）")
                page_indices.append(p - 1)

        stem = pdf_path.stem
        outputs: List[Path] = []

        for idx in page_indices:
            page = doc.load_page(idx)
            pdf_w, pdf_h = float(page.rect.width), float(page.rect.height)
            scale_result = resolve_raster_scale(pdf_w, pdf_h, policy=raster_policy)
            mat = fitz.Matrix(scale_result.scale, scale_result.scale)
            pix = page.get_pixmap(matrix=mat, alpha=False)
            out_path = out_dir / f"{stem}_page_{idx + 1:03d}.png"
            pix.save(str(out_path))
            outputs.append(out_path)

        return outputs
    finally:
        doc.close()


def pdf_raster_policy_from_config(raw: dict | None) -> RasterPolicy:
    """从 ``pdf`` 配置节构造栅格化策略。"""
    return raster_policy_from_mapping(dict((raw or {}).get("pdf") or {}))
