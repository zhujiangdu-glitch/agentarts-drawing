"""DWG 文本四块消费：CAD 出 PDF+text.json → 与 PDF 相同的 text_coord 管线（CAD 平替 OCR）。"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

from text_extract_service.config import load_config
from text_extract_service.pipeline.runner import run_text_extract, unwrap_merged_payload


@dataclass
class DwgTextConfig:
    """保留字段以兼容旧调用方；实际 DPI/VLM 以 text-extract 服务配置为准。"""

    layout_model_id: str = "layout_rtdetr"
    layout_model_version: Optional[str] = None
    raster_dpi: int = 150
    assign_min_overlap: float = 0.5
    assign_tolerance_pt: float = 2.0
    use_dual_panel: bool = False
    max_cells_in_prompt: int = 500
    run_vlm: bool = True


def dwg_text_config_from_service_cfg(service_cfg: Any) -> DwgTextConfig:
    """从 text-extract 服务配置构造 ``DwgTextConfig``（兼容旧入口）。"""
    raw = getattr(service_cfg, "raw", {}) or {}
    block = dict(raw.get("dwg_text") or {})
    pipe = dict(raw.get("pipeline") or {})
    struct = dict(block.get("structure") or {})
    return DwgTextConfig(
        layout_model_id=str(block.get("layout_model_id") or pipe.get("layout_model_id") or "layout_rtdetr"),
        layout_model_version=str(block.get("layout_model_version") or pipe.get("layout_model_version") or "").strip() or None,
        raster_dpi=int(block.get("raster_dpi") or pipe.get("raster_dpi") or 150),
        assign_min_overlap=float(block.get("assign_min_overlap", 0.5)),
        assign_tolerance_pt=float(block.get("assign_tolerance_pt", 2.0)),
        use_dual_panel=bool(block.get("use_dual_panel", False)),
        max_cells_in_prompt=int(struct.get("max_cells_in_prompt", 500)),
        run_vlm=bool(block.get("run_vlm", True)),
    )


def run_dwg_text_extract(
    pdf_path: str | Path,
    text_json_path: str | Path,
    output_dir: str | Path,
    *,
    page_1based: int = 1,
    cfg: Optional[DwgTextConfig] = None,
    job_id: str = "",
    job_label: str = "",
    layout_api: dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """单页 DWG 文本消费：与 PDF text_coord 同管线，Stage3 OCR 由 CAD text.json 平替。

    Args:
        pdf_path: CAD 对齐 PDF 路径。
        text_json_path: CAD 产出的 text.json 路径。
        output_dir: 本页产物根目录（其下写入 text_coord/）。
        page_1based: 页码（1-based）。
        cfg: 兼容旧参数；raster_dpi 优先于服务默认。
        job_id: 任务 ID。
        job_label: 任务展示名。
        layout_api: 忽略（版面 API 由服务配置决定）。

    Returns:
        含 merged / artifacts / stats / elapsed_sec 等的结果字典（形状兼容旧 dwg-text）。
    """
    del layout_api  # 版面走 text-extract 统一配置
    pdf_path = Path(pdf_path).expanduser().resolve()
    text_json_path = Path(text_json_path).expanduser().resolve()
    output_dir = Path(output_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    if not pdf_path.is_file():
        raise FileNotFoundError(f"PDF 不存在: {pdf_path}")
    if not text_json_path.is_file():
        raise FileNotFoundError(f"text.json 不存在: {text_json_path}")

    page_index = max(0, int(page_1based) - 1)
    service_cfg = load_config()
    dpi = int((cfg.raster_dpi if cfg is not None else 0) or service_cfg.raster_dpi or 150)

    t0 = time.perf_counter()
    result = run_text_extract(
        service_cfg,
        str(pdf_path),
        output_dir,
        job_id=job_id,
        job_label=job_label or pdf_path.name,
        raster_dpi=dpi,
        cad_text_json_path=str(text_json_path),
        cad_page_index_0=page_index,
    )
    elapsed = round(time.perf_counter() - t0, 3)

    artifacts = dict(result.get("artifacts") or {})
    merged_path = Path(str(artifacts.get("text_merged_json") or ""))
    merged_payload: Dict[str, Any] = {}
    if merged_path.is_file():
        import json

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

    # 兼容旧字段名，便于 routes / client
    artifacts.setdefault("merged_json", str(merged_path) if merged_path else "")
    artifacts["cad_text_json"] = str(text_json_path)
    artifacts["cad_pdf_path"] = str(pdf_path)
    artifacts["ocr_engine"] = "CAD"
    artifacts["pipeline"] = "text_coord_cad_ocr"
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
            "technical_requirements": len(merged_payload.get("technical_requirements") or []),
            "pipeline": "text_coord_cad_ocr",
            "parse_status": str(result.get("status") or ""),
        },
        "text_areas": result.get("text_areas"),
    }
