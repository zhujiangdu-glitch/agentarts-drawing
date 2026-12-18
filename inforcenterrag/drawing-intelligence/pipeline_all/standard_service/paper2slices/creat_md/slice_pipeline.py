from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

import cv2

from creat_md.catalog_index_md import CATALOG_SLICES_INDEX_MD, write_catalog_slices_index
from creat_md.slice_assets import SLICE_ASSETS_SUBDIR
from creat_md.catalog_tree import TitleNode, build_title_tree, roots_to_nested_dict, titles_to_flat_dict
from creat_md.config import LAYOUT_OUTPUT_SUBDIR, SliceConfig
from creat_md.layout_save import copy_or_save_layout_page
from creat_md.render import render_pdf_pages
from creat_md.slice_by_title import (
    collect_title_boxes_from_layout,
    make_title_id,
    title_sort_key,
    build_slices,
)
from creat_md.title_recognize import _get_ocr_engine, crop_title_region, recognize_title
from creat_md.vlm_client import get_vlm

logger = logging.getLogger(__name__)

TITLES_SUBDIR = "titles"
SLICES_SUBDIR = "slices"
CATALOG_FLAT = "catalog_titles.json"
CATALOG_TREE = "catalog_tree.json"
SLICES_MANIFEST = "slices_manifest.json"
CATALOG_SLICES_INDEX = CATALOG_SLICES_INDEX_MD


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


def run_slice_pipeline(
    pdf_path: str | Path,
    output_dir: str | Path,
    *,
    cfg: SliceConfig | None = None,
) -> Path:
    cfg = cfg or SliceConfig()
    pdf_path = Path(pdf_path).resolve()
    output_dir = Path(output_dir).resolve()
    stem = pdf_path.stem

    work_root = output_dir / "_work"
    render_dir = work_root / "render"
    layout_dir = output_dir / LAYOUT_OUTPUT_SUBDIR
    titles_dir = output_dir / TITLES_SUBDIR
    slices_dir = output_dir / SLICES_SUBDIR
    slice_assets_dir = output_dir / SLICE_ASSETS_SUBDIR
    for d in (work_root, render_dir, layout_dir, titles_dir, slices_dir, slice_assets_dir):
        d.mkdir(parents=True, exist_ok=True)

    t0 = time.time()
    page_images = render_pdf_pages(pdf_path, render_dir, dpi=cfg.dpi)

    vlm = get_vlm()
    if cfg.skip_page_classify:
        classifications = [
            {"page_index": idx, "category": "body", "skip_parse": False, "reason": "skip"}
            for idx, _ in page_images
        ]
    else:
        classifications = vlm.classify_document_pages_batch(
            page_images,
            max_workers=cfg.classify_workers,
            timeout=cfg.vlm_timeout,
        )

    (output_dir / f"{stem}_page_classifications.json").write_text(
        json.dumps(classifications, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    body_indices = _filter_body_pages(classifications, cfg.target_page_indices)
    if not body_indices:
        raise RuntimeError("无正文页可处理")

    logger.info("正文页 %d 页: %s", len(body_indices), body_indices)

    external_layout = Path(cfg.layout_json_dir) if cfg.layout_json_dir else None
    for page_index in body_indices:
        image_path = render_dir / f"page_{page_index:04d}.jpg"
        copy_or_save_layout_page(
            page_index,
            image_path,
            pdf_path,
            layout_dir,
            layout_model=cfg.layout_model,
            external_json_dir=external_layout,
            save_layout=cfg.save_layout_results,
        )

    ocr_engine = _get_ocr_engine(cfg.ocr_use_cuda)
    title_nodes: list[TitleNode] = []

    for page_index in body_indices:
        render_path = render_dir / f"page_{page_index:04d}.jpg"
        page_bgr = cv2.imread(str(render_path))
        if page_bgr is None:
            continue
        boxes = collect_title_boxes_from_layout(layout_dir, page_index, render_path)
        for seq, box_item in enumerate(boxes):
            bbox = box_item["box"]
            tid = make_title_id(page_index, seq)
            crop = crop_title_region(page_bgr, bbox)
            rec = recognize_title(
                crop,
                ocr_engine=ocr_engine,
                work_dir=titles_dir,
                title_id=tid,
                use_vlm_fallback=cfg.title_vlm_fallback,
                vlm_timeout=cfg.vlm_timeout,
            )
            cv2.imwrite(str(titles_dir / f"{tid}.jpg"), crop)
            title_nodes.append(
                TitleNode(
                    title_id=tid,
                    page_index=page_index,
                    bbox=bbox,
                    order=title_sort_key(page_index, bbox),
                    raw_text=rec["raw_text"],
                    section_key=rec["section_key"],
                    section_depth=rec["section_depth"],
                    title_only=rec["title_only"],
                    ocr_confidence=rec["ocr_confidence"],
                    recognize_source=rec["recognize_source"],
                    parse_method=rec["parse_method"],
                )
            )

    title_nodes.sort(key=lambda n: n.order)
    if not title_nodes:
        raise RuntimeError("未检测到 paragraph_title，请检查版面结果")

    roots = build_title_tree(title_nodes)
    by_id = {n.title_id: n for n in title_nodes}

    (output_dir / CATALOG_FLAT).write_text(
        json.dumps(titles_to_flat_dict(title_nodes), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tree_doc = {
        "document": stem,
        "input_pdf": str(pdf_path),
        "title_count": len(title_nodes),
        "roots": roots_to_nested_dict(roots, by_id),
    }
    (output_dir / CATALOG_TREE).write_text(
        json.dumps(tree_doc, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    slice_entries = build_slices(
        title_nodes,
        render_dir=render_dir,
        layout_dir=layout_dir,
        slices_dir=slices_dir,
        slice_assets_dir=slice_assets_dir,
        last_body_page=body_indices[-1],
        mask_noise=cfg.mask_noise_in_slices,
        dpi=int(cfg.dpi),
    )

    asset_total = sum(e.get("asset_count", 0) for e in slice_entries)
    manifest = {
        "input_pdf": str(pdf_path),
        "document": stem,
        "pipeline": "slice_by_paragraph_title",
        "body_page_indices": body_indices,
        "layout_dir": str(layout_dir),
        "slice_assets_dir": SLICE_ASSETS_SUBDIR,
        "catalog_tree": CATALOG_TREE,
        "catalog_titles": CATALOG_FLAT,
        "slice_count": len(slice_entries),
        "asset_count": asset_total,
        "slices": slice_entries,
        # 对外换算：像素 ↔ PDF pt；管理台高亮用同源渲染图可不换算
        "coordinate_meta": {
            "dpi": int(cfg.dpi),
            "page_index_base": 0,
            "origin": "top-left",
            "pixel_space": "render_page_pixel_xyxy",
            "pdf_space": "pdf_user_space_pt_xyxy_topleft",
            "px_to_pdf_pt": "pt = px * 72 / dpi",
            "pdf_pt_to_px": "px = pt * dpi / 72",
        },
    }
    manifest_path = output_dir / SLICES_MANIFEST
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    index_md_path = write_catalog_slices_index(output_dir)
    manifest["catalog_slices_index"] = CATALOG_SLICES_INDEX
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    elapsed = time.time() - t0
    logger.info(
        "切片完成: %d 个标题, %d 个切片, manifest=%s, index=%s (%.1fs)",
        len(title_nodes),
        len(slice_entries),
        manifest_path,
        index_md_path,
        elapsed,
    )
    return manifest_path
