"""为已有 slices_manifest 补写跨页 page_bands（不重跑版面/OCR）。"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from creat_md.catalog_tree import TitleNode, build_title_tree
from creat_md.config import LAYOUT_OUTPUT_SUBDIR
from creat_md.slice_by_title import (
    compute_slice_groups,
    iter_slice_page_bands,
    serialize_page_band,
)
from creat_md.slice_pipeline import CATALOG_FLAT, SLICES_MANIFEST

logger = logging.getLogger(__name__)


def _titles_from_flat(rows: list[dict[str, Any]]) -> list[TitleNode]:
    nodes: list[TitleNode] = []
    for t in rows:
        nodes.append(
            TitleNode(
                title_id=str(t.get("title_id") or ""),
                page_index=int(t.get("page_index") or 0),
                bbox=[int(x) for x in (t.get("bbox") or [0, 0, 0, 0])],
                order=int(t.get("order") or 0),
                raw_text=str(t.get("raw_text") or ""),
                section_key=t.get("section_key"),
                section_depth=int(t.get("section_depth") or 0),
                title_only=str(t.get("title_only") or ""),
                ocr_confidence=float(t.get("ocr_confidence") or 0.0),
                recognize_source=str(t.get("recognize_source") or ""),
                parse_method=str(t.get("parse_method") or ""),
                level_in_tree=int(t.get("level_in_tree") or 0),
                parent_title_id=t.get("parent_title_id"),
                title_path=list(t.get("title_path") or []),
                children_ids=list(t.get("children_ids") or []),
            )
        )
    nodes.sort(key=lambda n: n.order)
    # 若扁平数据已含树字段，仍重建一次以保证与切片组一致
    build_title_tree(nodes)
    return nodes


def backfill_page_bands(
    output_dir: str | Path,
    *,
    persist: bool = True,
    force: bool = False,
) -> dict[str, Any]:
    """
    用 catalog_titles + 已有 render/layout 重算各切片 page_bands。

    返回更新后的 manifest（dict）。缺依赖时原样返回。
    """
    output_dir = Path(output_dir).resolve()
    manifest_path = output_dir / SLICES_MANIFEST
    if not manifest_path.is_file():
        raise FileNotFoundError(f"缺少 {manifest_path}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    slices = list(manifest.get("slices") or [])
    if not slices:
        return manifest
    if not force and all(isinstance(s.get("page_bands"), list) and s.get("page_bands") for s in slices):
        return manifest

    titles_path = output_dir / CATALOG_FLAT
    if not titles_path.is_file():
        logger.warning("backfill_page_bands: 缺少 %s，跳过", titles_path)
        return manifest

    render_dir = output_dir / "_work" / "render"
    layout_dir = output_dir / LAYOUT_OUTPUT_SUBDIR
    if not render_dir.is_dir() or not layout_dir.is_dir():
        logger.warning(
            "backfill_page_bands: 缺少 render/layout（%s / %s），跳过",
            render_dir,
            layout_dir,
        )
        return manifest

    flat = json.loads(titles_path.read_text(encoding="utf-8"))
    if not isinstance(flat, list) or not flat:
        logger.warning("backfill_page_bands: catalog_titles 为空，跳过")
        return manifest

    titles = _titles_from_flat(flat)
    body = list(manifest.get("body_page_indices") or [])
    last_body = max(body) if body else max(n.page_index for n in titles)
    groups = compute_slice_groups(titles, layout_dir=layout_dir, render_dir=render_dir)

    meta = dict(manifest.get("coordinate_meta") or {})
    dpi = int(meta.get("dpi") or 150)
    if "coordinate_meta" not in manifest:
        manifest["coordinate_meta"] = {
            "dpi": dpi,
            "page_index_base": 0,
            "origin": "top-left",
            "pixel_space": "render_page_pixel_xyxy",
            "pdf_space": "pdf_user_space_pt_xyxy_topleft",
            "px_to_pdf_pt": "pt = px * 72 / dpi",
            "pdf_pt_to_px": "px = pt * dpi / 72",
        }

    by_slice_id: dict[str, list[dict[str, Any]]] = {}
    for group in groups:
        next_idx = group[-1] + 1 if group[-1] + 1 < len(titles) else None
        anchor = titles[group[-1]]
        slice_id = f"s_{anchor.title_id}"
        bands = iter_slice_page_bands(
            titles,
            group,
            next_idx,
            render_dir=render_dir,
            layout_dir=layout_dir,
            last_body_page=last_body,
            mask_noise=True,
        )
        by_slice_id[slice_id] = [serialize_page_band(b, dpi=dpi) for b in bands]

    updated = 0
    for entry in slices:
        sid = str(entry.get("slice_id") or "")
        if not sid:
            continue
        existing = entry.get("page_bands")
        has_pdf = (
            isinstance(existing, list)
            and existing
            and isinstance(existing[0], dict)
            and existing[0].get("box_pdf_pt")
        )
        if not force and has_pdf:
            continue
        bands = by_slice_id.get(sid)
        if bands is None:
            entry["page_bands"] = []
            continue
        entry["page_bands"] = bands
        updated += 1

    manifest["slices"] = slices
    if persist and updated:
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        logger.info("backfill_page_bands: 已写入 %s（更新 %d 条）", manifest_path, updated)
    return manifest
