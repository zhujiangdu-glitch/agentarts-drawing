"""上传文件落盘与类型推断（对齐 dimension 上传体验）。

供 ``POST /v1/extract/upload`` 使用：保存到服务 data_dir，PDF 按页转 PNG。
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Sequence

_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}


def is_pdf_bytes(content: bytes) -> bool:
    return content[:5].startswith(b"%PDF-")


def guess_upload_suffix(filename: str, content: bytes) -> str:
    """根据文件名与内容推断扩展名。"""
    ext = Path(filename or "").suffix.lower()
    if is_pdf_bytes(content):
        return ".pdf"
    if ext in _IMAGE_SUFFIXES or ext == ".pdf":
        return ext or ".png"
    return ext or ".png"


def is_image_suffix(suffix: str) -> bool:
    return suffix.lower() in _IMAGE_SUFFIXES


def parse_pages_form(pages: Optional[str]) -> Optional[List[int]]:
    """解析 ``pages`` 表单：``1,2,3``（支持中文逗号）；空则 None。"""
    if not pages or not str(pages).strip():
        return None
    out: List[int] = []
    for part in str(pages).replace("，", ",").split(","):
        part = part.strip()
        if part:
            out.append(int(part))
    return out or None


def pdf_page_to_png(
    pdf_path: Path,
    out_dir: Path,
    *,
    dpi: int = 150,
    page: int = 1,
) -> Path:
    """将 PDF 指定页（1-based）渲染为 PNG。

    文本提取单次请求只处理一页；多页请多次上传或分次指定 ``pages``。
    """
    try:
        import fitz  # PyMuPDF
    except ImportError as e:
        raise ImportError("PDF 转换需要 PyMuPDF，请执行: pip install pymupdf") from e

    pdf_path = pdf_path.expanduser().resolve()
    if not pdf_path.is_file():
        raise FileNotFoundError(f"PDF 不存在: {pdf_path}")

    out_dir = out_dir.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    doc = fitz.open(pdf_path)
    try:
        total = doc.page_count
        if total == 0:
            raise ValueError(f"PDF 无有效页面: {pdf_path}")
        if page < 1 or page > total:
            raise ValueError(f"页码 {page} 超出范围（PDF 共 {total} 页）")
        zoom = dpi / 72.0
        pix = doc.load_page(page - 1).get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        out_path = out_dir / f"page_{page:03d}.png"
        pix.save(str(out_path))
        return out_path
    finally:
        doc.close()


def resolve_upload_image(
    work_root: Path,
    *,
    filename: str,
    content: bytes,
    dpi: int,
    pages: Optional[Sequence[int]] = None,
) -> tuple[Path, list[str]]:
    """落盘上传内容并得到可供 pipeline 使用的页图路径。

    Returns:
        (image_path, warnings)
    """
    warnings: list[str] = []
    suffix = guess_upload_suffix(filename, content)
    if suffix == ".pdf":
        pdf_path = work_root / "input.pdf"
        pdf_path.write_bytes(content)
        page_list = list(pages) if pages else [1]
        if len(page_list) > 1:
            warnings.append(
                f"文本提取单次仅处理一页，已取 pages 中第一页={page_list[0]}；"
                f"忽略其余 {page_list[1:]}"
            )
        page = page_list[0]
        raster_dir = work_root / "_pdf_pages"
        image_path = pdf_page_to_png(pdf_path, raster_dir, dpi=dpi, page=page)
        return image_path, warnings

    if not is_image_suffix(suffix):
        raise ValueError(f"不支持的文件类型: {suffix}（支持 .pdf 或常见图片格式）")

    image_path = work_root / f"input{suffix}"
    image_path.write_bytes(content)
    return image_path, warnings
