#!/usr/bin/env python3
"""
第一阶段：PDF → Markdown + assets

默认配置见 creat_md/config.py。
输出目录默认为 creat_md/output/<PDF 主文件名>/。

  export VLM_API_KEY="sk-xxx"
  python -m creat_md.run

  python -m creat_md.run --pages 26 --skip-classify --dry-run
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
    Phase1Config,
    resolve_default_layout_json_dir,
    resolve_default_pdf,
    resolve_output_dir,
)
from creat_md.pipeline import run_phase1


def _parse_pages(s: str | None) -> list[int] | None:
    if not s:
        return None
    return [int(x.strip()) for x in s.split(",") if x.strip()]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="PDF 第一阶段：分 band VLM 生成 Markdown",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--pdf",
        default=None,
        help=f"输入 PDF（默认: {DEFAULT_PDF}）",
    )
    parser.add_argument(
        "--output",
        default=None,
        help=f"输出目录（默认: {DEFAULT_OUTPUT_BASE}/<PDF主文件名>）",
    )
    parser.add_argument("--dpi", type=int, default=150)
    parser.add_argument("--layout-model", default="PP-DocLayout-L")
    parser.add_argument(
        "--layout-json-dir",
        default=None,
        help="已有 res_page_*.json 目录；默认尝试 output_results/<PDF主文件名>；空字符串强制在线 Layout",
    )
    parser.add_argument("--pages", default=None, help="仅处理指定页，0-based，逗号分隔，如 25,26")
    parser.add_argument("--skip-classify", action="store_true", help="跳过 VLM 杂页过滤")
    parser.add_argument("--classify-workers", type=int, default=4)
    parser.add_argument("--context-chars", type=int, default=800, help="band VLM 前文上下文长度")
    parser.add_argument("--vlm-timeout", type=int, default=180)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="不调用 band VLM，仅验证版面分 band 与组装",
    )
    parser.add_argument(
        "--no-save-layout",
        action="store_true",
        help="不保存每页版面 JSON/可视化到 output/.../layout/",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )

    pdf_path = resolve_default_pdf(args.pdf)
    if not pdf_path.is_file():
        raise FileNotFoundError(
            f"PDF 不存在: {pdf_path}\n"
            f"请修改 config.DEFAULT_PDF 或使用 --pdf 指定路径"
        )

    output_dir = resolve_output_dir(pdf_path, args.output)

    layout_json_dir = resolve_default_layout_json_dir(pdf_path, args.layout_json_dir)
    if layout_json_dir and not Path(layout_json_dir).is_dir():
        logging.warning("版面 JSON 目录不存在，将在线 Layout 推理: %s", layout_json_dir)
        layout_json_dir = None

    logging.info("PDF: %s", pdf_path)
    logging.info("输出: %s", output_dir)

    cfg = Phase1Config(
        dpi=args.dpi,
        layout_model=args.layout_model,
        layout_json_dir=layout_json_dir,
        target_page_indices=_parse_pages(args.pages),
        skip_page_classify=args.skip_classify,
        classify_workers=args.classify_workers,
        context_max_chars=args.context_chars,
        vlm_timeout=args.vlm_timeout,
        dry_run=args.dry_run,
        save_layout_results=not args.no_save_layout,
    )

    run_phase1(pdf_path, output_dir, cfg=cfg)


if __name__ == "__main__":
    main()
