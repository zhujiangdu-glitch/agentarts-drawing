"""PRT 技术要求 PDF note 适配器（仅 legacy_structure）。

text_coord 单轨已改为主轨 note 区强制 Paddle，不再二次补跑。
本模块保留给 ``pipeline=legacy_structure`` + ``tech_requirements.source=pdf``。
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


def normalize_tech_requirements_source(raw: Any) -> str:
    """配置归一：仅允许 ``pdf`` / ``off``，其它值回退 ``pdf``。"""
    val = str(raw or "pdf").strip().lower()
    if val in {"off", "0", "false", "no", "none", "disabled"}:
        return "off"
    if val in {"pdf", "pdf_note", "on", "1", "true", "yes"}:
        return "pdf"
    logger.warning("未知 tech_requirements.source=%r，回退 pdf", raw)
    return "pdf"


def _normalize_tech_items(raw: Any) -> List[Dict[str, Any]]:
    if raw is None:
        return []
    if isinstance(raw, str) and raw.strip():
        return [{"text": raw.strip()}]
    if not isinstance(raw, list):
        return []
    out: List[Dict[str, Any]] = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            out.append({"text": item.strip()})
        elif isinstance(item, dict):
            row = dict(item)
            text = row.get("text")
            if text is None or not str(text).strip():
                continue
            row["text"] = str(text).strip()
            out.append(row)
    return out


def extract_tech_requirements_via_pdf(
    pdf_path: str | Path,
    *,
    page_1based: int = 1,
    output_dir: str | Path,
    service_cfg: Any,
    layout_api: Optional[Dict[str, Any]] = None,
    raster_dpi: Optional[int] = None,
    job_id: str = "",
    status_callback: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """对 CAD 对齐 PDF 跑 PDF note 轨，只返回技术要求。

    产物落在 ``output_dir/pdf_note_tech/page_XXX/``（含 stage0～final）。
    """
    from drawing_review_service.logging.job_context import job_logger
    from text_extract_service.pipeline.runner import _resolve_pipeline_module
    from text_extract_service.pipeline.vlm_retry import install_vlm_retry_on_demo

    pdf_path = Path(pdf_path).expanduser().resolve()
    output_dir = Path(output_dir).expanduser().resolve()
    page_dir = output_dir / "pdf_note_tech" / f"page_{int(page_1based):03d}"
    page_dir.mkdir(parents=True, exist_ok=True)

    log = job_logger(
        __name__,
        job_id=job_id or None,
        job_label=pdf_path.name,
        stage="parse",
        track="prt_pdf_note_tech",
    )

    def notify(msg: str) -> None:
        log.info("%s", msg)
        if status_callback:
            status_callback(msg)

    if not pdf_path.is_file():
        raise FileNotFoundError(f"PDF 不存在: {pdf_path}")

    t0 = time.perf_counter()
    pipe = _resolve_pipeline_module(service_cfg)
    pipe.VLM_BACKEND = "openai"
    pipe.RUN_LAYOUT = True
    pipe.RUN_OCR = True
    pipe.RUN_VLM = True
    dpi = int(raster_dpi or getattr(service_cfg, "raster_dpi", 150) or 150)
    pipe.RASTER_DPI = dpi

    vlm_demo = pipe._load_vlm_demo()
    vlm_demo.VLM_BACKEND = "openai"
    install_vlm_retry_on_demo(
        vlm_demo,
        retry=service_cfg.vlm_retry,
        api_tokens=service_cfg.vlm_api_tokens,
        api_token_entries=service_cfg.vlm_api_token_entries,
        log=log,
    )

    api_base = service_cfg.vlm_api_base_url.rstrip("/")
    if not api_base.endswith(("/v1", "/v2")):
        api_base = f"{api_base}/v1" if api_base else api_base
    vlm_entry = service_cfg.pick_vlm_token_entry()
    api_token = vlm_entry.token

    layout_model = None
    api = layout_api
    if api is None:
        api = {
            "base_url": getattr(service_cfg, "layout_api_base_url", "") or None,
            "mode": getattr(service_cfg, "layout_api_mode", "upload"),
            "timeout_sec": getattr(service_cfg, "layout_api_timeout_sec", 180),
            "conf": None,
        }
        if not api["base_url"]:
            from pipeline_shared.ai_model_client import default_layout_api

            api = default_layout_api()

    ocr_engine = pipe.create_paddleocr_engine()
    page_index_0 = max(0, int(page_1based) - 1)
    src = pipe.RasterPageSource(
        path=str(pdf_path),
        page_index_0=page_index_0,
        total_pages=max(1, page_index_0 + 1),
        is_pdf=True,
    )

    notify(f"PRT 技术要求走 PDF note 轨 pdf={pdf_path.name} page={page_1based}")
    summary = pipe.process_one_page(
        src,
        page_dir,
        layout_model,
        ocr_engine,
        vlm_demo,
        api_base,
        service_cfg.vlm_model_name,
        api_token,
        dpi=dpi,
        skip_vlm=False,
        status_callback=notify,
        layout_api=api,
        notes_only=True,
    )

    merged = dict(summary.get("merged") or {})
    stage3 = page_dir / "stage3_ocr"
    ocr_payloads: Dict[str, Any] = {}
    if stage3.is_dir():
        for json_f in sorted(stage3.glob("*_ocr.json")):
            cid = json_f.stem.replace("_ocr", "")
            try:
                ocr_payloads[cid] = json.loads(json_f.read_text(encoding="utf-8"))
            except Exception:
                continue
    if ocr_payloads:
        pipe.recompute_merged_boxes_from_ocr_data(merged, ocr_payloads)

    items = _normalize_tech_items(merged.get("technical_requirements"))
    merged_path = page_dir / "final" / "merged.json"
    merged_path.parent.mkdir(parents=True, exist_ok=True)
    merged["technical_requirements"] = items or None
    merged_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")

    meta = {
        "source": "pdf_note",
        "pdf_path": str(pdf_path),
        "page_1based": int(page_1based),
        "item_count": len(items),
        "elapsed_sec": round(time.perf_counter() - t0, 3),
        "page_dir": str(page_dir),
        "merged_json": str(merged_path),
        "crop_count": len(summary.get("crop_metas") or []),
        "notes_only": True,
    }
    (page_dir / "tech_source.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    notify(f"PDF note 技术要求完成 count={len(items)} elapsed={meta['elapsed_sec']}s")
    return {
        "items": items,
        "source": "pdf_note",
        "meta": meta,
        "artifacts": {
            "pdf_note_tech_dir": str(page_dir),
            "pdf_note_tech_merged": str(merged_path),
        },
    }
