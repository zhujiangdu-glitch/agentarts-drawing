"""PRT 文本消费。

默认与 DWG 对齐：``text_coord`` + CAD text.json 平替 Stage3 OCR。
旧轨 ``legacy_structure``（定区→Stage4a 分类/规则或 VLM→可选 PDF note）仍可通过配置切换；
其中 ``rule_row_col`` 规则化通路保留，待 CAD 补齐 row/col 后可继续使用。
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional

from pipeline_shared.model_registry import try_resolve_model_weights
from text_extract_service.dwg_text.layout_assign import render_page_pil
from text_extract_service.prt_text.mask import PrtMaskConfig, prt_mask_config_from_raw
from text_extract_service.prt_text.pdf_note_tech import (
    extract_tech_requirements_via_pdf,
    normalize_tech_requirements_source,
)
from text_extract_service.prt_text.regions import resolve_page_regions
from text_extract_service.prt_text.structure import structure_page_regions
from text_extract_service.prt_text.table_io import (
    is_prt_chinese_table_format,
    load_prt_json,
    normalize_prt_document,
)

# text_coord=与 DWG 同管线；legacy_structure=旧自研 structure（含规则/VLM）
_PIPELINE_TEXT_COORD = "text_coord"
_PIPELINE_LEGACY = "legacy_structure"


def _normalize_pipeline_mode(raw: Any) -> str:
    val = str(raw or _PIPELINE_TEXT_COORD).strip().lower()
    if val in {
        "legacy",
        "legacy_structure",
        "structure",
        "prt_structure",
        "old",
    }:
        return _PIPELINE_LEGACY
    return _PIPELINE_TEXT_COORD


@dataclass
class PrtTextConfig:
    layout_model_id: str = "layout_rtdetr"
    layout_model_version: Optional[str] = None
    raster_dpi: int = 150
    layout_fallback: bool = True
    assign_min_overlap: float = 0.5
    assign_tolerance_pt: float = 2.0
    use_dual_panel: bool = False
    max_cells_in_prompt: int = 500
    run_vlm: bool = True
    # text_coord（默认）| legacy_structure
    pipeline: str = _PIPELINE_TEXT_COORD
    # text_coord 下默认 off：主轨 note 区强制 Paddle，不再二次补跑
    # legacy_structure 仍可用 pdf 补跑旧 PDF note 子轨
    tech_requirements_source: str = "off"
    mask: PrtMaskConfig = field(default_factory=PrtMaskConfig)


def _apply_prt_env(cfg: PrtTextConfig) -> None:
    os.environ["PRT_ASSIGN_MIN_OVERLAP"] = str(cfg.assign_min_overlap)
    os.environ["PRT_ASSIGN_TOLERANCE_PT"] = str(cfg.assign_tolerance_pt)
    os.environ["PRT_USE_DUAL_PANEL"] = "1" if cfg.use_dual_panel else "0"
    os.environ["DWG_ASSIGN_MIN_OVERLAP"] = str(cfg.assign_min_overlap)
    os.environ["DWG_ASSIGN_TOLERANCE_PT"] = str(cfg.assign_tolerance_pt)
    os.environ["PRT_VLM_TIMEOUT"] = os.environ.get("PRT_VLM_TIMEOUT", os.environ.get("DWG_VLM_TIMEOUT", "300"))
    os.environ["PRT_TECH_REQUIREMENTS_SOURCE"] = cfg.tech_requirements_source
    os.environ["PRT_TEXT_PIPELINE"] = cfg.pipeline


def prt_text_config_from_service_cfg(service_cfg: Any) -> PrtTextConfig:
    raw = getattr(service_cfg, "raw", {}) or {}
    block = dict(raw.get("prt_text") or {})
    pipe = dict(raw.get("pipeline") or {})
    struct = dict(block.get("structure") or {})
    mask_raw = dict(block.get("mask") or {})
    tech_block = dict(block.get("tech_requirements") or {})
    env_tech = str(os.environ.get("PRT_TECH_REQUIREMENTS_SOURCE", "")).strip()
    env_pipe = str(os.environ.get("PRT_TEXT_PIPELINE", "")).strip()
    pipeline = _normalize_pipeline_mode(env_pipe or block.get("pipeline") or _PIPELINE_TEXT_COORD)
    # text_coord 默认 off（主轨 note=Paddle）；legacy 默认仍可 pdf
    default_tech = "pdf" if pipeline == _PIPELINE_LEGACY else "off"
    tech_src = normalize_tech_requirements_source(
        env_tech or tech_block.get("source") or default_tech
    )
    return PrtTextConfig(
        layout_model_id=str(block.get("layout_model_id") or pipe.get("layout_model_id") or "layout_rtdetr"),
        layout_model_version=str(block.get("layout_model_version") or pipe.get("layout_model_version") or "").strip() or None,
        raster_dpi=int(block.get("raster_dpi") or pipe.get("raster_dpi") or 150),
        layout_fallback=bool(block.get("layout_fallback", True)),
        assign_min_overlap=float(block.get("assign_min_overlap", 0.5)),
        assign_tolerance_pt=float(block.get("assign_tolerance_pt", 2.0)),
        use_dual_panel=bool(block.get("use_dual_panel", False)),
        max_cells_in_prompt=int(struct.get("max_cells_in_prompt", 500)),
        run_vlm=bool(block.get("run_vlm", True)),
        pipeline=pipeline,
        tech_requirements_source=tech_src,
        mask=prt_mask_config_from_raw(mask_raw),
    )


def _ensure_pages_json_for_cad_ocr(text_json_path: Path, output_dir: Path) -> Path:
    """保证 CAD-OCR 吃得到 pages 形态；中文「表格」离线样例先归一化落盘。"""
    raw = load_prt_json(text_json_path)
    if not is_prt_chinese_table_format(raw):
        return text_json_path
    normalized = normalize_prt_document(raw)
    # 写成 CAD-OCR / normalize_dwg_document 可直接消费的 pages 形态
    pages_payload = {
        "coordinate_unit": normalized.get("coordinate_unit") or "pdf_pt",
        "meta": dict(raw.get("meta") or {}),
        "pages": [],
    }
    for page in normalized.get("pages") or []:
        tables_out = []
        for table in page.get("tables") or []:
            cells_out = []
            for cell in table.get("cells") or []:
                if not isinstance(cell, dict):
                    continue
                bbox = list(cell.get("bbox_pdf") or cell.get("pdf_rect") or cell.get("bbox") or [])
                cells_out.append(
                    {
                        "bbox": bbox,
                        "text": cell.get("text") or "",
                        "row": cell.get("row"),
                        "col": cell.get("col"),
                        "row_end": cell.get("row_end"),
                        "col_end": cell.get("col_end"),
                        "font": {
                            "family": cell.get("font"),
                            "size_pt": cell.get("font_size"),
                            "color": cell.get("font_color"),
                        },
                    }
                )
            tables_out.append(
                {
                    "table_index": table.get("table_index"),
                    "page_index": page.get("page_index"),
                    "cells": cells_out,
                }
            )
        pages_payload["pages"].append(
            {
                "page_index": page.get("page_index"),
                "tables": tables_out,
            }
        )
    out = output_dir / "cad_text_pages.json"
    out.write_text(json.dumps(pages_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def _merge_tech_from_pdf_note(
    *,
    pdf_path: Path,
    page_1based: int,
    output_dir: Path,
    service_cfg: Any,
    layout_api: Optional[dict[str, Any]],
    raster_dpi: int,
    job_id: str,
    merged_payload: Dict[str, Any],
) -> tuple[Dict[str, Any], str, Dict[str, Any]]:
    tech_result = extract_tech_requirements_via_pdf(
        pdf_path,
        page_1based=page_1based,
        output_dir=output_dir,
        service_cfg=service_cfg,
        layout_api=layout_api,
        raster_dpi=raster_dpi,
        job_id=job_id,
    )
    merged_payload = dict(merged_payload)
    merged_payload["technical_requirements"] = list(tech_result.get("items") or [])
    tech_source = str(tech_result.get("source") or "pdf_note")
    merged_payload["tech_requirements_source"] = tech_source
    merged_payload["tech_requirements_meta"] = tech_result.get("meta") or {}
    tables_meta = merged_payload.get("tables_meta")
    if isinstance(tables_meta, dict):
        tables_meta = dict(tables_meta)
        tables_meta["tech_requirements_source"] = tech_source
        tables_meta["tech_requirements_meta"] = tech_result.get("meta") or {}
        merged_payload["tables_meta"] = tables_meta
    arts = {
        "tech_requirements_source": tech_source,
        "pdf_note_tech_dir": str(output_dir / "pdf_note_tech" / f"page_{int(page_1based):03d}"),
        "pdf_note_tech_merged": str(
            output_dir / "pdf_note_tech" / f"page_{int(page_1based):03d}" / "final" / "merged.json"
        ),
    }
    return merged_payload, tech_source, arts


def _run_text_coord_cad_ocr(
    *,
    pdf_path: Path,
    text_json_path: Path,
    output_dir: Path,
    page_1based: int,
    cfg: PrtTextConfig,
    job_id: str,
    job_label: str,
    layout_api: Optional[dict[str, Any]],
    service_cfg: Any,
) -> Dict[str, Any]:
    """与 ``run_dwg_text_extract`` 同构：text_coord + CAD 平替 OCR。"""
    from text_extract_service.config import load_config
    from text_extract_service.pipeline.runner import run_text_extract, unwrap_merged_payload

    if service_cfg is None:
        service_cfg = load_config()

    page_index = max(0, int(page_1based) - 1)
    cad_json = _ensure_pages_json_for_cad_ocr(text_json_path, output_dir)
    dpi = int(cfg.raster_dpi or getattr(service_cfg, "raster_dpi", 150) or 150)

    t0 = time.perf_counter()
    # 单轨：table 等用 CAD-OCR；note（技术要求）强制 Paddle，不再二次 Layout 补跑
    result = run_text_extract(
        service_cfg,
        str(pdf_path),
        output_dir,
        job_id=job_id,
        job_label=job_label or pdf_path.name,
        raster_dpi=dpi,
        cad_text_json_path=str(cad_json),
        cad_page_index_0=page_index,
        cad_ocr_force_paddle_regions=["note"],
    )

    artifacts = dict(result.get("artifacts") or {})
    merged_path = Path(str(artifacts.get("text_merged_json") or ""))
    merged_payload: Dict[str, Any] = {}
    if merged_path.is_file():
        merged_payload = unwrap_merged_payload(json.loads(merged_path.read_text(encoding="utf-8")))
    else:
        ta = result.get("text_areas") or {}
        if hasattr(ta, "to_dict"):
            ta = ta.to_dict()
        if isinstance(ta, dict):
            merged_payload = {
                "title_block": list(ta.get("title_block") or []),
                "bom": list(ta.get("bom") or []),
                "revisions": list(ta.get("revisions") or []),
                "technical_requirements": ta.get("technical_requirements"),
                "additional_block": list(ta.get("additional_block") or []),
            }

    tech_source = "text_coord_note_paddle"
    merged_payload = dict(merged_payload)
    merged_payload["tech_requirements_source"] = tech_source
    # text_coord 不再二次补跑；tech_requirements.source=pdf 仅对 legacy_structure 生效

    elapsed = round(time.perf_counter() - t0, 3)
    artifacts.setdefault("merged_json", str(merged_path) if merged_path else "")
    artifacts["cad_text_json"] = str(text_json_path)
    artifacts["cad_text_json_for_ocr"] = str(cad_json)
    artifacts["cad_pdf_path"] = str(pdf_path)
    artifacts["ocr_engine"] = "CAD+Paddle(note)"
    artifacts["pipeline"] = "text_coord_cad_ocr"
    artifacts["tech_requirements_source"] = tech_source
    artifacts["cad_ocr_force_paddle_regions"] = "note"
    if result.get("error_message"):
        artifacts["parse_error"] = str(result.get("error_message"))

    return {
        "pdf_path": str(pdf_path),
        "text_json_path": str(text_json_path),
        "page_index": page_index,
        "page_1based": page_1based,
        "output_dir": str(output_dir),
        "merged_path": str(merged_path) if merged_path else "",
        "merged": merged_payload,
        "elapsed_sec": elapsed,
        "job_id": job_id,
        "job_label": job_label,
        "artifacts": {k: str(v) for k, v in artifacts.items() if v is not None},
        "stats": {
            "title_block": len(merged_payload.get("title_block") or []),
            "bom": len(merged_payload.get("bom") or []),
            "revisions": len(merged_payload.get("revisions") or []),
            "additional_block": len(merged_payload.get("additional_block") or []),
            "technical_requirements": len(merged_payload.get("technical_requirements") or []),
            "pipeline": "text_coord_cad_ocr",
            "tech_requirements_source": tech_source,
            "parse_status": str(result.get("status") or ""),
        },
        "text_areas": result.get("text_areas"),
    }


def _run_legacy_structure(
    *,
    pdf_path: Path,
    text_json_path: Path,
    output_dir: Path,
    page_1based: int,
    cfg: PrtTextConfig,
    job_id: str,
    job_label: str,
    layout_api: Optional[dict[str, Any]],
    service_cfg: Any,
) -> Dict[str, Any]:
    """旧轨：CAD/Layout 定区 → structure（规则 row/col 优先，否则 VLM）→ 可选 PDF note。"""
    from text_extract_service.pipeline.runner import unwrap_merged_payload

    t0 = time.perf_counter()
    page_index = max(0, int(page_1based) - 1)

    raw_doc = load_prt_json(text_json_path)
    doc = normalize_prt_document(raw_doc)

    weights = try_resolve_model_weights(cfg.layout_model_id, version=cfg.layout_model_version)
    if not layout_api:
        from pipeline_shared.ai_model_client import default_layout_api

        layout_api = default_layout_api()
    layout_model = None

    layout_dir = output_dir / "layout"
    assign_result = resolve_page_regions(
        pdf_path,
        doc,
        page_index,
        layout_dir,
        layout_model=layout_model,
        weights=weights,
        dpi=cfg.raster_dpi,
        tolerance_pt=cfg.assign_tolerance_pt,
        min_overlap=cfg.assign_min_overlap,
        layout_fallback=cfg.layout_fallback,
        layout_api=layout_api,
    )

    page_img, page_w, page_h, scale = render_page_pil(
        pdf_path, page_index, dpi=cfg.raster_dpi,
    )

    struct_dir = output_dir / "structure"
    struct_result = structure_page_regions(
        page_img,
        page_w=page_w,
        page_h=page_h,
        scale=scale,
        logical_regions=assign_result.get("logical_regions") or [],
        unassigned=assign_result.get("unassigned") or [],
        output_dir=struct_dir,
        source_json=str(text_json_path),
        source_pdf=str(pdf_path),
        mask=cfg.mask,
        run_vlm=cfg.run_vlm,
        page_1based=page_1based,
        total_pages=1,
        max_cells_in_prompt=cfg.max_cells_in_prompt,
    )
    merged_payload = unwrap_merged_payload(struct_result)

    tech_source = "off"
    extra_arts: Dict[str, Any] = {}
    if cfg.tech_requirements_source == "pdf":
        if service_cfg is None:
            from text_extract_service.config import load_config

            service_cfg = load_config()
        merged_payload, tech_source, extra_arts = _merge_tech_from_pdf_note(
            pdf_path=pdf_path,
            page_1based=page_1based,
            output_dir=output_dir,
            service_cfg=service_cfg,
            layout_api=layout_api,
            raster_dpi=cfg.raster_dpi,
            job_id=job_id,
            merged_payload=merged_payload,
        )

    final_dir = output_dir / "final"
    final_dir.mkdir(parents=True, exist_ok=True)
    merged_path = final_dir / "merged.json"
    merged_path.write_text(json.dumps(merged_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    elapsed = round(time.perf_counter() - t0, 3)
    region_source = assign_result.get("region_source") or (
        "layout_fallback" if assign_result.get("assignment_path") else "cad_tables"
    )
    artifacts: Dict[str, Any] = {
        "layout_dir": str(layout_dir),
        "structure_dir": str(struct_dir),
        "merged_json": str(merged_path),
        "assignment_json": assign_result.get("assignment_path", ""),
        "layout_vis": assign_result.get("layout_vis", ""),
        "overlay_assigned": assign_result.get("overlay_assigned", ""),
        "region_source": region_source,
        "tech_requirements_source": tech_source,
        "pipeline": "legacy_structure",
    }
    artifacts.update(extra_arts)

    return {
        "pdf_path": str(pdf_path),
        "text_json_path": str(text_json_path),
        "page_index": page_index,
        "page_1based": page_1based,
        "output_dir": str(output_dir),
        "merged_path": str(merged_path),
        "merged": merged_payload,
        "elapsed_sec": elapsed,
        "job_id": job_id,
        "job_label": job_label,
        "artifacts": artifacts,
        "stats": {
            "region_count": len(assign_result.get("logical_regions") or []),
            "unassigned_count": len(assign_result.get("unassigned") or []),
            "title_block": len(merged_payload.get("title_block") or []),
            "bom": len(merged_payload.get("bom") or []),
            "revisions": len(merged_payload.get("revisions") or []),
            "additional_block": len(merged_payload.get("additional_block") or []),
            "technical_requirements": len(merged_payload.get("technical_requirements") or []),
            "region_source": region_source,
            "tech_requirements_source": tech_source,
            "pipeline": "legacy_structure",
        },
    }


def run_prt_text_extract(
    pdf_path: str | Path,
    text_json_path: str | Path,
    output_dir: str | Path,
    *,
    page_1based: int = 1,
    cfg: Optional[PrtTextConfig] = None,
    job_id: str = "",
    job_label: str = "",
    layout_api: dict[str, Any] | None = None,
    service_cfg: Any = None,
) -> Dict[str, Any]:
    """单页 PRT 文本消费入口（返回结构对齐 ``run_dwg_text_extract``）。

    默认 ``cfg.pipeline=text_coord``：与 DWG 相同 text_coord + CAD-OCR；
    ``legacy_structure`` 保留旧 structure（含 row/col 规则化与 VLM 回退）。
    """
    cfg = cfg or PrtTextConfig()
    _apply_prt_env(cfg)

    pdf_path = Path(pdf_path).expanduser().resolve()
    text_json_path = Path(text_json_path).expanduser().resolve()
    output_dir = Path(output_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    if not pdf_path.is_file():
        raise FileNotFoundError(f"PDF 不存在: {pdf_path}")
    if not text_json_path.is_file():
        raise FileNotFoundError(f"text.json 不存在: {text_json_path}")

    if cfg.pipeline == _PIPELINE_LEGACY:
        return _run_legacy_structure(
            pdf_path=pdf_path,
            text_json_path=text_json_path,
            output_dir=output_dir,
            page_1based=page_1based,
            cfg=cfg,
            job_id=job_id,
            job_label=job_label,
            layout_api=layout_api,
            service_cfg=service_cfg,
        )

    return _run_text_coord_cad_ocr(
        pdf_path=pdf_path,
        text_json_path=text_json_path,
        output_dir=output_dir,
        page_1based=page_1based,
        cfg=cfg,
        job_id=job_id,
        job_label=job_label,
        layout_api=layout_api,
        service_cfg=service_cfg,
    )
