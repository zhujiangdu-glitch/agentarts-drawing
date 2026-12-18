#!/usr/bin/env python3
"""
按 paragraph_title 切片：标题 OCR → 目录树 → 切片图。

  cd 001drawing_kb
  python -m creat_md.run_slice

  python -m creat_md.run_slice --pdf demo_markdown/xxx.pdf --skip-classify
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from creat_md.config import (
    DEFAULT_OUTPUT_BASE,
    DEFAULT_PDF,
    SliceConfig,
    resolve_default_layout_json_dir,
    resolve_default_pdf,
    resolve_output_dir,
)
from creat_md.catalog_index_md import write_catalog_slices_index
from creat_md.slice_pipeline import run_slice_pipeline


def _parse_pages(s: str | None) -> list[int] | None:
    if not s:
        return None
    return [int(x.strip()) for x in s.split(",") if x.strip()]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="标准文档：按 paragraph_title 切片（标题 OCR + 目录树）",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--pdf", default=None, help=f"输入 PDF（默认 {DEFAULT_PDF.name}）")
    parser.add_argument(
        "--output",
        default=None,
        help=f"输出目录（默认 {DEFAULT_OUTPUT_BASE}/<PDF主文件名>）",
    )
    parser.add_argument("--dpi", type=int, default=150)
    parser.add_argument("--layout-model", default="PP-DocLayout-L")
    parser.add_argument("--layout-json-dir", default=None)
    parser.add_argument("--pages", default=None)
    parser.add_argument("--skip-classify", action="store_true")
    parser.add_argument("--classify-workers", type=int, default=4)
    parser.add_argument("--vlm-timeout", type=int, default=120)
    parser.add_argument(
        "--no-ocr-cuda",
        action="store_true",
        help="标题 OCR 使用 CPU（默认启用 GPU / use_cuda=True）",
    )
    parser.add_argument(
        "--no-title-vlm",
        action="store_true",
        help="关闭标题 VLM 兜底（仅 OCR）",
    )
    parser.add_argument("--no-save-layout", action="store_true")
    parser.add_argument(
        "--no-mask-noise",
        action="store_true",
        help="切片图不涂白页眉/页脚/页码（默认会 mask）",
    )
    parser.add_argument(
        "--index-only",
        action="store_true",
        help="仅从已有 catalog_titles + slices_manifest 生成 catalog_slices_index.md",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )

    pdf_path = resolve_default_pdf(args.pdf)
    if not pdf_path.is_file():
        raise FileNotFoundError(f"PDF 不存在: {pdf_path}")

    output_dir = resolve_output_dir(pdf_path, args.output)
    layout_json_dir = resolve_default_layout_json_dir(pdf_path, args.layout_json_dir)
    if layout_json_dir and not Path(layout_json_dir).is_dir():
        logging.warning("版面 JSON 目录不存在，将在线 Layout: %s", layout_json_dir)
        layout_json_dir = None

    cfg = SliceConfig(
        dpi=args.dpi,
        layout_model=args.layout_model,
        layout_json_dir=layout_json_dir,
        target_page_indices=_parse_pages(args.pages),
        skip_page_classify=args.skip_classify,
        classify_workers=args.classify_workers,
        vlm_timeout=args.vlm_timeout,
        save_layout_results=not args.no_save_layout,
        ocr_use_cuda=not args.no_ocr_cuda,
        title_vlm_fallback=not args.no_title_vlm,
        mask_noise_in_slices=not args.no_mask_noise,
    )

    logging.info("PDF: %s", pdf_path)
    logging.info("输出: %s", output_dir)

    if args.index_only:
        write_catalog_slices_index(output_dir)
        return

    run_slice_pipeline(pdf_path, output_dir, cfg=cfg)


if __name__ == "__main__":
    main()
