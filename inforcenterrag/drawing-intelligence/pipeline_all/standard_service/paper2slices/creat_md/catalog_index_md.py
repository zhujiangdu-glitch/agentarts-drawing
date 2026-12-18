from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any
from urllib.parse import quote

logger = logging.getLogger(__name__)

CATALOG_SLICES_INDEX_MD = "catalog_slices_index.md"


def _heading_marks(level: int) -> str:
    """按目录层级生成 Markdown 标题前缀（1–6 级）。"""
    lv = max(1, min(int(level or 1), 6))
    return "#" * lv + " "


def _md_link(path: str, label: str) -> str:
    """相对路径超链接（对路径中的空格等做编码）。"""
    encoded = quote(path, safe="/")
    return f"[{label}]({encoded})"


def _asset_link_label(asset: dict[str, Any]) -> str:
    label_cn = asset.get("label_cn") or "图"
    caption = (asset.get("caption") or "").strip()
    if caption:
        return f"{label_cn} · {caption}"
    stem = Path(asset.get("image") or "").stem
    return f"{label_cn} · {stem}" if stem else label_cn


def _render_asset_lines(assets: list[dict[str, Any]]) -> list[str]:
    if not assets:
        return []
    lines: list[str] = []
    for asset in assets:
        rel = asset.get("image") or ""
        if not rel:
            continue
        page = asset.get("page_index")
        parts = [_md_link(rel, _asset_link_label(asset))]
        if page is not None:
            parts.append(f"p{page}")
        lines.append(f"  - {' · '.join(parts)}")
    return lines


def _build_title_to_slice(manifest_slices: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """title_id → 所属切片条目（含合并进该切片的标题）。"""
    out: dict[str, dict[str, Any]] = {}
    for entry in manifest_slices:
        ids = list(entry.get("title_ids_merged") or [])
        anchor = entry.get("title_id")
        if anchor and anchor not in ids:
            ids.append(anchor)
        for tid in ids:
            out[tid] = entry
    return out


def render_catalog_slices_index(
    *,
    document: str,
    input_pdf: str,
    titles: list[dict[str, Any]],
    manifest_slices: list[dict[str, Any]],
) -> str:
    """生成「目录名 + # 层级 + 切片链接」的 Markdown 正文。"""
    title_to_slice = _build_title_to_slice(manifest_slices)
    sorted_titles = sorted(titles, key=lambda t: t.get("order", 0))
    asset_total = sum(s.get("asset_count", len(s.get("assets") or [])) for s in manifest_slices)

    lines: list[str] = [
        f"# {document} — 目录与切片索引",
        "",
        f"- 源 PDF：`{input_pdf}`",
        f"- 标题数：{len(sorted_titles)}",
        f"- 切片数：{len(manifest_slices)}",
        f"- 图/表资产数：{asset_total}",
        "",
        "---",
        "",
    ]

    for t in sorted_titles:
        tid = t.get("title_id", "")
        name = (t.get("raw_text") or t.get("title_only") or tid).strip()
        level = t.get("level_in_tree") or 1
        lines.append(f"{_heading_marks(level)}{name}")

        entry = title_to_slice.get(tid)
        if entry is None:
            lines.append("")
            lines.append("*（本节无对应切片）*")
        else:
            rel_image = entry.get("image") or ""
            slice_id = entry.get("slice_id", "")
            page_range = entry.get("page_range") or []
            empty = entry.get("content_empty", False)
            merged = entry.get("merged_empty_parent", False)

            if empty or not rel_image:
                lines.append("")
                lines.append("*（切片为空或未生成图片）*")
            else:
                link_label = slice_id or Path(rel_image).name
                lines.append("")
                meta: list[str] = [_md_link(rel_image, link_label)]
                if len(page_range) >= 2:
                    meta.append(f"页 {page_range[0]}–{page_range[1]}")
                elif len(page_range) == 1:
                    meta.append(f"页 {page_range[0]}")
                if merged and tid != entry.get("title_id"):
                    meta.append("合并切片")
                lines.append(" · ".join(meta))

                assets = entry.get("assets") or []
                if assets:
                    lines.extend(_render_asset_lines(assets))

        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def write_catalog_slices_index(
    output_dir: Path,
    *,
    manifest_path: Path | None = None,
    titles_path: Path | None = None,
    out_name: str = CATALOG_SLICES_INDEX_MD,
) -> Path:
    """
    从已有 catalog_titles.json + slices_manifest.json 写出查验用 Markdown。
    可在不重跑流水线时单独调用。
    """
    output_dir = Path(output_dir).resolve()
    manifest_path = manifest_path or (output_dir / "slices_manifest.json")
    titles_path = titles_path or (output_dir / "catalog_titles.json")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    titles = json.loads(titles_path.read_text(encoding="utf-8"))
    if not isinstance(titles, list):
        raise ValueError(f"期望 catalog_titles 为数组: {titles_path}")

    md = render_catalog_slices_index(
        document=manifest.get("document") or output_dir.name,
        input_pdf=manifest.get("input_pdf") or "",
        titles=titles,
        manifest_slices=manifest.get("slices") or [],
    )
    out_path = output_dir / out_name
    out_path.write_text(md, encoding="utf-8")
    logger.info("目录切片索引: %s", out_path)
    return out_path
