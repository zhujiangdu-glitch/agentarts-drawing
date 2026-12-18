from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

from creat_md.assemble import assemble_page_markdown, merge_document_markdown, tail_context
from creat_md.config import LAYOUT_OUTPUT_SUBDIR, Phase1Config
from creat_md.layout_save import copy_or_save_layout_page
from creat_md.page_bands import PagePlan, build_page_plan
from creat_md.render import render_pdf_pages
from creat_md.vlm_band import vlm_band_to_markdown
from creat_md.vlm_client import get_vlm

logger = logging.getLogger(__name__)


def _filter_body_pages(
    classifications: list[dict[str, Any]],
    target_indices: list[int] | None,
) -> list[int]:
    body: list[int] = []
    for c in classifications:
        idx = c["page_index"]
        if target_indices is not None and idx not in target_indices:
            continue
        if not c.get("skip_parse", False):
            body.append(idx)
    return sorted(body)


def run_phase1(
    pdf_path: str | Path,
    output_dir: str | Path,
    *,
    cfg: Phase1Config | None = None,
) -> Path:
    """
    第一阶段主流程：PDF → 全书 Markdown + assets/。

    :return: 全书 Markdown 路径
    """
    cfg = cfg or Phase1Config()
    pdf_path = Path(pdf_path).resolve()
    output_dir = Path(output_dir).resolve()
    stem = pdf_path.stem

    work_root = output_dir / "_work"
    render_dir = work_root / "render"
    bands_dir = work_root / "bands"
    pages_dir = output_dir / "pages"
    assets_dir = output_dir / "assets"
    layout_dir = output_dir / LAYOUT_OUTPUT_SUBDIR
    for d in (work_root, render_dir, bands_dir, pages_dir, assets_dir, layout_dir):
        d.mkdir(parents=True, exist_ok=True)

    t0 = time.time()
    page_images = render_pdf_pages(pdf_path, render_dir, dpi=cfg.dpi)

    vlm = get_vlm()
    if cfg.skip_page_classify:
        classifications = [
            {
                "page_index": idx,
                "category": "body",
                "skip_parse": False,
                "reason": "skip_page_classify",
            }
            for idx, _ in page_images
        ]
    else:
        logger.info("VLM 页面分类（workers=%d）...", cfg.classify_workers)
        classifications = vlm.classify_document_pages_batch(
            page_images,
            max_workers=cfg.classify_workers,
            timeout=cfg.vlm_timeout,
        )

    classify_path = output_dir / f"{stem}_page_classifications.json"
    classify_path.write_text(
        json.dumps(classifications, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    body_indices = _filter_body_pages(classifications, cfg.target_page_indices)
    if not body_indices:
        raise RuntimeError("无正文页可处理，请检查分类结果或 --pages 参数")

    logger.info("正文页共 %d 页: %s", len(body_indices), body_indices)

    prior_context = ""
    page_markdowns: list[tuple[int, str]] = []
    manifest_pages: list[dict[str, Any]] = []

    for page_index in body_indices:
        image_path = render_dir / f"page_{page_index:04d}.jpg"
        if not image_path.is_file():
            raise FileNotFoundError(f"缺少渲染图: {image_path}")

        logger.info("===== 处理第 %d 页 =====", page_index + 1)
        external_layout = Path(cfg.layout_json_dir) if cfg.layout_json_dir else None
        layout_boxes, layout_json = copy_or_save_layout_page(
            page_index,
            image_path,
            pdf_path,
            layout_dir,
            layout_model=cfg.layout_model,
            external_json_dir=external_layout,
            save_layout=cfg.save_layout_results,
        )
        plan = build_page_plan(
            page_index,
            image_path,
            layout_boxes,
            assets_dir,
            bands_dir,
            cfg=cfg,
        )

        band_md: dict[int, str] = {}
        for band in sorted(plan.bands, key=lambda b: b.band_index):
            logger.info(
                "  band %d | y=%s | text_boxes≈%d",
                band.band_index,
                band.y_range,
                band.text_box_count,
            )
            if cfg.dry_run:
                md = f"<!-- dry-run band {band.band_index} y={band.y_range} -->"
            else:
                md = vlm_band_to_markdown(
                    band.crop_path,
                    prior_context,
                    timeout=cfg.vlm_timeout,
                )
            band_md[band.band_index] = md
            prior_context = tail_context(
                prior_context + "\n\n" + md,
                cfg.context_max_chars,
            )

        page_md = assemble_page_markdown(plan, band_md)
        page_path = pages_dir / f"page_{page_index:03d}.md"
        page_path.write_text(page_md, encoding="utf-8")
        page_markdowns.append((page_index, page_md))

        manifest_pages.append(
            _page_manifest_entry(plan, band_md, layout_json=layout_json),
        )

    doc_md = merge_document_markdown(page_markdowns)
    doc_path = output_dir / f"{stem}.md"
    doc_path.write_text(doc_md, encoding="utf-8")

    manifest = {
        "input_pdf": str(pdf_path),
        "document_md": str(doc_path),
        "assets_dir": str(assets_dir),
        "layout_dir": str(layout_dir),
        "body_page_indices": body_indices,
        "pages": manifest_pages,
    }
    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    elapsed = time.time() - t0
    logger.info("完成。全书 Markdown: %s（%.1fs）", doc_path, elapsed)
    return doc_path


def _page_manifest_entry(
    plan: PagePlan,
    band_md: dict[int, str],
    *,
    layout_json: Path | None = None,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "page_index": plan.page_index,
        "bands": [
            {
                "band_index": b.band_index,
                "y_range": b.y_range,
                "crop_path": b.crop_path,
                "md_chars": len(band_md.get(b.band_index, "")),
            }
            for b in plan.bands
        ],
        "figures": [
            {
                "asset_id": f.asset_id,
                "label": f.label,
                "rel_path": f.rel_path,
                "caption": f.caption,
            }
            for f in plan.figures
        ],
        "stream": plan.stream,
    }
    if layout_json is not None:
        entry["layout_json"] = str(layout_json)
    return entry
