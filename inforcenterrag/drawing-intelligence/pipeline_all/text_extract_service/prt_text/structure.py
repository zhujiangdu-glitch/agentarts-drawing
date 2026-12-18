"""PRT 逻辑区结构化：Stage4a 打标 → mask/VLM 或规则聚合 → merged.json。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from PIL import Image

from pipeline_shared.text_table_core.dual_panel import dwg_needs_dual_panel
from text_extract_service.dwg_text.cell_enrich import (
    build_cells_prompt,
    build_masked_image,
    build_whiten_image,
    crop_bounds_with_padding,
    enrich_tabular_rows,
    enrich_title_block,
    extract_tabular_rows,
)
from text_extract_service.dwg_text.structure_runner import (
    BOM_VLM_PROMPT,
    REVISIONS_VLM_PROMPT,
    TECH_VLM_PROMPT,
    TAG_TO_TABLE_TYPE,
    _align_bom_rows_to_headers,
    _build_type_prompt,
    _enrich_generic_rows,
    _extract_sort_key,
    _filter_invented_revision_rows,
    _headers_from_bom_payload,
    _normalize_title_rows,
    _run_typed_extract_passes,
    build_dwg_dual_panel,
    call_vlm_json,
    crop_table_from_page,
    render_dwg_id_panel,
    tags_to_display_labels,
    tags_to_table_types,
)
from text_extract_service.prt_text.classify import classify_region_crop
from text_extract_service.prt_text.mask import PrtMaskConfig
from text_extract_service.prt_text.table_io import cells_have_row_col

ADDITIONAL_VLM_PROMPT = (
    "你是工程图纸附加栏结构化助手。\n"
    "附图：原文字已内缩置白，格内标注 [cell_id]原文。\n"
    "附加 JSON 为各 cell 真值（id 与图上 [id] 一致）。\n\n"
    "任务：输出 additional_block 数组，每项包含 label、value、cell_ids。\n"
    "规则：依据布局配对；不得翻译；禁止臆造字段名。\n\n"
    "cells JSON：\n{cells_json}\n\n"
    '只返回 JSON：{{"additional_block":[{{"label":"...","value":"...","cell_ids":["0"]}}]}}'
)


def _call_vlm_kv_block(masked_path: Path, cells: list[dict], *, result_key: str) -> dict[str, Any]:
    from text_extract_service.dwg_text.cell_enrich import TITLE_VLM_PROMPT
    from text_extract_service.prt_text.classify import call_vlm_json

    prompt_tpl = ADDITIONAL_VLM_PROMPT if result_key == "additional_block" else TITLE_VLM_PROMPT
    cells_json = build_cells_prompt(cells)
    prompt = prompt_tpl.format(cells_json=cells_json)
    return call_vlm_json(masked_path, prompt)


CHANGE_HEADER_ROW = 0


def _write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def _needs_dual_panel(tags: list[str]) -> bool:
    flag = os.environ.get("PRT_USE_DUAL_PANEL", os.environ.get("DWG_USE_DUAL_PANEL", "")).strip().lower()
    yaml_on = flag in {"1", "true", "yes", "on"}
    return dwg_needs_dual_panel(tags=tags, yaml_enabled=yaml_on)


def _apply_mask_env(mask: PrtMaskConfig) -> None:
    os.environ["PRT_MASK_SKIP_EMPTY_TEXT"] = "1" if mask.skip_empty_text else "0"


def _extract_title_with_mask(
    *,
    crop_img: Image.Image,
    cells: list[dict],
    crop_bounds: tuple[float, float, float, float],
    page_h: float,
    scale: float,
    table_dir: Path,
    mask: PrtMaskConfig,
    table_index: int,
    result_key: str,
) -> tuple[list[dict], dict[str, Any]]:
    """标题栏 / 附加栏：内缩置白 + 重填 → VLM KV。"""
    whiten = build_whiten_image(
        crop_img,
        cells,
        crop_bounds,
        page_h=page_h,
        scale=scale,
        shrink_pt=mask.shrink_pt,
        shrink_ratio=mask.shrink_ratio,
    )
    whiten_path = table_dir / "whiten.png"
    whiten.save(whiten_path)

    masked = build_masked_image(
        whiten,
        cells,
        max_font_size=mask.label_max_font,
        padding_px=mask.label_padding_px,
    )
    masked_path = table_dir / "masked.png"
    masked.save(masked_path)

    vlm_raw = _call_vlm_kv_block(masked_path, cells, result_key=result_key)
    _write_json(table_dir / f"vlm_{result_key}_raw.json", vlm_raw)
    rows = vlm_raw.get(result_key) or vlm_raw.get("title_block") or []
    return list(rows), {
        "whiten": str(whiten_path.resolve()),
        "masked": str(masked_path.resolve()),
        "vlm_raw": str((table_dir / f"vlm_{result_key}_raw.json").resolve()),
    }


def _extract_tabular_by_rules(
    cells: list[dict],
    *,
    tags: list[str],
    table_index: int,
) -> tuple[str, list[dict]]:
    """有 row/col 时规则聚合明细/变更。"""
    if "revisions" in tags or "revisions_header_only" in tags:
        rows = extract_tabular_rows(
            cells,
            header_row=CHANGE_HEADER_ROW,
            table_index=table_index,
        )
        return "revisions", rows
    rows = extract_tabular_rows(cells, table_index=table_index)
    return "bom", rows


def structure_page_regions(
    page_img: Image.Image,
    *,
    page_w: float,
    page_h: float,
    scale: float,
    logical_regions: list[dict[str, Any]],
    unassigned: list[dict[str, Any]],
    output_dir: Path,
    source_json: str,
    source_pdf: str,
    mask: PrtMaskConfig,
    run_vlm: bool = True,
    page_1based: int = 1,
    total_pages: int = 1,
    max_cells_in_prompt: int = 500,
) -> dict[str, Any]:
    """PRT 单页结构化：裁切分类 → mask/规则/VLM 抽取 → merged.json。

    Args:
        page_img: 本页光栅图（PIL）。
        page_w: 页宽（PDF pt）。
        page_h: 页高（PDF pt）。
        scale: PDF pt → 像素缩放比。
        logical_regions: Layout 归属后的逻辑区域列表（含 cells）。
        unassigned: 未归属 cell 列表。
        output_dir: 结构化产物目录（tables / final）。
        source_json: 源 text.json 路径。
        source_pdf: 源 PDF 路径。
        mask: 标题栏/附加栏 mask 配置。
        run_vlm: 是否调用 VLM 分类/抽取。
        page_1based: 当前页码（1-based，供打标 prompt）。
        total_pages: 总页数（供打标 prompt）。
        max_cells_in_prompt: 写入 VLM prompt 的最大 cell 数。

    Returns:
        含 ``merged`` / ``merged_path`` / ``tables`` 的结果字典。
    """
    _apply_mask_env(mask)
    tables_root = output_dir / "tables"
    tables_root.mkdir(parents=True, exist_ok=True)

    merged: dict[str, Any] = {
        "source_json": source_json,
        "source_pdf": source_pdf,
        "page_size": {"width": page_w, "height": page_h},
        "title_block": [],
        "bom": [],
        "revisions": [],
        "technical_requirements": [],
        "additional_block": [],
        "tables_meta": [],
        "assignment": {
            "region_count": len(logical_regions),
            "unassigned_count": len(unassigned),
            "unassigned_ids": [c.get("dwg_orig_id") or c.get("id") for c in unassigned],
        },
        "structure_method": "prt_stage4a_mask_or_rules",
    }

    all_cells_by_id: dict[str, dict] = {}
    tables_bundle: list[dict[str, Any]] = []
    work_items: list[dict[str, Any]] = []
    shared_bom_headers: list[str] | None = None

    padding_pt = mask.crop_padding_pt

    # —— 阶段 1：裁切 + 分类（收集 work_items）——
    for region in logical_regions:
        ti = int(region["region_index"])
        cells = list(region.get("cells") or [])
        for c in cells:
            all_cells_by_id[c["id"]] = c

        bounds = tuple(region.get("pdf_rect") or region.get("layout_pdf_rect") or (0, 0, 0, 0))
        if bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
            continue

        crop_bounds = crop_bounds_with_padding(bounds)  # type: ignore[arg-type]
        # 覆盖为可配 padding
        xmin, ymin, xmax, ymax = bounds
        crop_bounds = (
            xmin - padding_pt,
            ymin - padding_pt,
            xmax + padding_pt,
            ymax + padding_pt,
        )

        crop_img = crop_table_from_page(
            page_img,
            bounds,
            page_h=page_h,
            scale=scale,
            padding_pt=padding_pt,
        )
        table_dir = tables_root / f"table{ti}"
        table_dir.mkdir(parents=True, exist_ok=True)
        crop_path = table_dir / "crop.png"
        crop_img.save(crop_path)

        region_type = str(region.get("region_type") or "table").lower()
        if region_type == "note":
            cls = {
                "tags": ["technical_requirements"],
                "tag_labels": tags_to_display_labels(["technical_requirements"]),
                "confidence": float(region.get("layout_confidence") or 1.0),
                "reason": "layout note → 技术要求",
                "method": "layout_note",
            }
            tags = ["technical_requirements"]
            table_types = ["技术要求"]
        elif run_vlm:
            cls = classify_region_crop(
                crop_path,
                cells=cells,
                page_1based=page_1based,
                total_pages=total_pages,
            )
            tags = list(cls.get("tags") or ["other"])
            table_types = tags_to_table_types(tags)
        else:
            cls = {"tags": ["other"], "method": "skipped", "confidence": 0.0, "reason": "run_vlm=false"}
            tags = ["other"]
            table_types = ["other"]

        cls["tags"] = tags
        cls["tag_labels"] = tags_to_display_labels(tags)
        cls["table_types"] = table_types
        cls["region_type"] = region_type
        _write_json(table_dir / "classify.json", cls)

        if (table_types == ["other"] and region_type != "note") or not cells:
            meta = {
                "table_index": ti,
                "tags": tags,
                "skipped": True,
                "cell_count": len(cells),
                "classify_method": cls.get("method"),
                "reason": cls.get("reason"),
                "error": cls.get("error") or (
                    cls.get("reason") if str(cls.get("method") or "").endswith("_failed") else ""
                ),
                "artifacts": {
                    "crop": str(crop_path.resolve()),
                    "classify": str((table_dir / "classify.json").resolve()),
                },
            }
            merged["tables_meta"].append(meta)
            if meta.get("error"):
                sources = merged.setdefault("sources", [])
                sources.append({
                    "crop_id": f"table{ti}",
                    "table_index": ti,
                    "error": meta["error"],
                    "method": meta.get("classify_method"),
                })
            tables_bundle.append({
                "table_index": ti,
                "tags": tags,
                "skipped": True,
                "artifacts": meta["artifacts"],
            })
            continue

        use_dual = _needs_dual_panel(tags) if region_type != "note" else False
        work_items.append({
            "ti": ti,
            "region_type": region_type,
            "tags": tags,
            "table_types": table_types,
            "cls": cls,
            "cells": cells,
            "bounds": bounds,
            "crop_bounds": crop_bounds,
            "crop_img": crop_img,
            "crop_path": crop_path,
            "table_dir": table_dir,
            "use_dual": use_dual,
        })

    work_items.sort(key=lambda w: (_extract_sort_key(w["tags"]), w["ti"]))

    # —— 阶段 2：按序抽取（mask / 行列规则 / VLM 回退）——
    for item in work_items:
        ti = item["ti"]
        tags = item["tags"]
        table_types = item["table_types"]
        cells = item["cells"]
        table_dir = item["table_dir"]
        crop_path = item["crop_path"]
        crop_img = item["crop_img"]
        crop_bounds = item["crop_bounds"]
        region_type = item["region_type"]
        use_dual = item["use_dual"]

        dual_path = table_dir / "dual_panel.png"
        id_panel_path = table_dir / "id_panel.png"
        render_dwg_id_panel(
            crop_img.width, crop_img.height, cells, crop_bounds, page_h=page_h, scale=scale,
        ).save(id_panel_path)
        if use_dual:
            build_dwg_dual_panel(
                crop_img, cells, crop_bounds,
                page_h=page_h, scale=scale, out_path=dual_path,
            )
            vlm_image_path = dual_path
        else:
            vlm_image_path = crop_path

        extract: dict[str, Any] = {
            "table_index": ti,
            "tags": tags,
            "tag_labels": tags_to_display_labels(tags),
            "table_types": table_types,
            "structure_method": "prt_stage4a_mask_or_rules",
            "use_dual_panel": use_dual,
        }
        artifacts = {
            "crop": str(crop_path.resolve()),
            "classify": str((table_dir / "classify.json").resolve()),
            "id_panel": str(id_panel_path.resolve()),
            "vlm_image": str(vlm_image_path.resolve()),
        }

        if run_vlm and region_type == "note":
            try:
                prompt = TECH_VLM_PROMPT.format(
                    image_desc="输入为表格区域 **原切图**。\n",
                    cells_json=build_cells_prompt(cells),
                )
                vlm_raw = call_vlm_json(vlm_image_path, prompt)
                _write_json(table_dir / "vlm_tech_raw.json", vlm_raw)
                tech_rows = _enrich_generic_rows(
                    [{"text": r.get("text"), "cell_ids": r.get("cell_ids") or []}
                     for r in (vlm_raw.get("technical_requirements") or []) if isinstance(r, dict)],
                    all_cells_by_id,
                    page_w,
                    page_h,
                    table_index=ti,
                )
                merged["technical_requirements"].extend(tech_rows)
                extract["technical_requirements"] = tech_rows
            except Exception as exc:
                extract["error"] = str(exc)

        elif run_vlm:
            has_rc = cells_have_row_col(cells)
            mask_tags = {"title_block", "additional_block"} & set(tags)
            tabular_tags = {"bom", "bom_body_only", "bom_header_only", "revisions", "revisions_header_only"} & set(tags)

            for tag in sorted(mask_tags):
                key = "additional_block" if tag == "additional_block" else "title_block"
                rows, mask_arts = _extract_title_with_mask(
                    crop_img=crop_img,
                    cells=cells,
                    crop_bounds=crop_bounds,
                    page_h=page_h,
                    scale=scale,
                    table_dir=table_dir,
                    mask=mask,
                    table_index=ti,
                    result_key=key if key != "title_block" else "title_block",
                )
                artifacts.update(mask_arts)
                normalized = _normalize_title_rows(rows, all_cells_by_id, table_index=ti)
                enriched = enrich_title_block(normalized, all_cells_by_id, page_w, page_h, table_index=ti)
                merged[key].extend(enriched)
                extract[key] = enriched

            if tabular_tags and has_rc:
                kind, rule_rows = _extract_tabular_by_rules(cells, tags=tags, table_index=ti)
                enrich_tabular_rows(rule_rows, all_cells_by_id, page_w, page_h)
                if kind == "revisions":
                    rule_rows = _filter_invented_revision_rows(rule_rows, cells)
                    merged["revisions"].extend(rule_rows)
                else:
                    merged["bom"].extend(rule_rows)
                extract[kind] = rule_rows
                extract["extract_mode"] = "rule_row_col"
            elif tabular_tags:
                parts, passes, headers = _run_typed_extract_passes(
                    vlm_image_path=vlm_image_path,
                    table_dir=table_dir,
                    table_types=table_types,
                    tags=tags,
                    cells=cells,
                    all_cells_by_id=all_cells_by_id,
                    page_w=page_w,
                    page_h=page_h,
                    table_index=ti,
                    merged=merged,
                    use_dual_panel=use_dual,
                    shared_bom_headers=shared_bom_headers,
                )
                extract.update(parts)
                extract["passes"] = passes
                extract["extract_mode"] = "vlm_fallback_no_rowcol"
                if headers and "bom_body_only" not in tags:
                    shared_bom_headers = headers
                if headers:
                    rows = merged.get("bom") or []
                    merged["bom"] = _align_bom_rows_to_headers(rows, headers)

        _write_json(table_dir / "extract.json", extract)
        merged["tables_meta"].append({
            "table_index": ti,
            "tags": tags,
            "cell_count": len(cells),
            "artifacts_dir": str(table_dir.resolve()),
        })
        tables_bundle.append({
            "table_index": ti,
            "tags": tags,
            "artifacts": artifacts,
            "extract": extract,
        })

    # —— 阶段 3：落盘 merged.json ——
    final_dir = output_dir / "final"
    final_dir.mkdir(parents=True, exist_ok=True)
    merged_path = final_dir / "merged.json"
    _write_json(merged_path, merged)

    return {
        "merged": merged,
        "merged_path": str(merged_path.resolve()),
        "tables": tables_bundle,
    }
