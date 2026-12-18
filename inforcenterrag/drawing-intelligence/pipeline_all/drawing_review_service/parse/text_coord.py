"""文本区域坐标解析：Layout → OCR → VLM（003 pipeline 封装）。"""

from __future__ import annotations

import importlib.util
import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from drawing_review_service.models.schemas import TextAreaData
from drawing_review_service.parse.text_regions import compute_text_area_regions

logger = logging.getLogger(__name__)


def _import_pipeline_module(script_path: Path) -> Any:
    name = "layout_ocr_vlm_pipeline_003"
    spec = importlib.util.spec_from_file_location(name, script_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载坐标 pipeline: {script_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _load_ocr_payloads(stage3_dir: Path) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if not stage3_dir.is_dir():
        return out
    for json_f in sorted(stage3_dir.glob("*_ocr.json")):
        cid = json_f.stem.replace("_ocr", "")
        try:
            out[cid] = json.loads(json_f.read_text(encoding="utf-8"))
        except Exception:
            continue
    return out


def _load_crop_metas(stage2_dir: Path) -> List[Dict[str, Any]]:
    if not stage2_dir.is_dir():
        return []
    metas: List[Dict[str, Any]] = []
    for meta_f in sorted(stage2_dir.glob("*_meta.json")):
        try:
            metas.append(json.loads(meta_f.read_text(encoding="utf-8")))
        except Exception:
            continue
    return metas


def _clean_rows(rows: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(rows, list):
        return out
    for row in rows:
        if not isinstance(row, dict):
            continue
        r = dict(row)
        if r.pop("is_inferred", None):
            continue
        out.append(r)
    return out


def _merged_to_text_areas(merged: Dict[str, Any]) -> TextAreaData:
    tech = merged.get("technical_requirements")
    tech_list: Optional[List[Any]] = None
    if isinstance(tech, list):
        tech_list = []
        for item in tech:
            if isinstance(item, str):
                tech_list.append({"text": item, "ocr_line_indices": []})
            elif isinstance(item, dict):
                tech_list.append(dict(item))
    elif isinstance(tech, str) and tech.strip():
        tech_list = [{"text": tech.strip(), "ocr_line_indices": []}]

    return TextAreaData(
        title_block=_clean_rows(merged.get("title_block")),
        bom=_clean_rows(merged.get("bom")),
        revisions=_clean_rows(merged.get("revisions")),
        technical_requirements=tech_list,
        additional_block=_clean_rows(merged.get("additional_block")),
    )


def run_text_coord_parse(
    image_path: str,
    output_dir: Path,
    *,
    pipeline_script: Path,
    layout_weights: Path,
    llm_api_base: str,
    llm_model: str,
    llm_token: str,
    raster_dpi: int = 150,
    vlm_retry: Optional[Any] = None,
    vlm_api_tokens: Optional[List[str]] = None,
) -> Tuple[TextAreaData, Dict[str, str]]:
    """对单张光栅图运行坐标 pipeline，返回 TextAreaData 与产物路径。"""
    pipe = _import_pipeline_module(pipeline_script)
    pipe.VLM_BACKEND = "openai"
    pipe.RUN_LAYOUT = True
    pipe.RUN_OCR = True
    pipe.RUN_VLM = True
    pipe.RASTER_DPI = raster_dpi

    vlm_demo = pipe._load_vlm_demo()
    vlm_demo.VLM_BACKEND = "openai"
    if vlm_retry is not None:
        from text_extract_service.pipeline.vlm_retry import install_vlm_retry_on_demo

        install_vlm_retry_on_demo(
            vlm_demo,
            retry=vlm_retry,
            api_tokens=list(vlm_api_tokens or ([llm_token] if llm_token else [])),
            log=logger,
        )
    api_base = llm_api_base.rstrip("/")
    if not api_base.endswith(("/v1", "/v2")):
        api_base = f"{api_base}/v1" if api_base else api_base
    model_name = llm_model
    api_token = llm_token
    if api_token and not api_token.lower().startswith("bearer "):
        api_token = f"Bearer {api_token.strip()}"

    image_path = str(Path(image_path).expanduser().resolve())
    text_root = output_dir / "text_coord"
    page_dir = text_root / "page_001"
    page_dir.mkdir(parents=True, exist_ok=True)

    src = pipe.RasterPageSource(path=image_path, page_index_0=0, total_pages=1, is_pdf=False)

    def notify(msg: str) -> None:
        logger.info("[text-coord] %s", msg)

    from pipeline_shared.ai_model_client import default_layout_api

    layout_model = None
    ocr_engine = pipe.create_paddleocr_engine()
    layout_api = default_layout_api()

    summary = pipe.process_one_page(
        src,
        page_dir,
        layout_model,
        ocr_engine,
        vlm_demo,
        api_base,
        model_name,
        api_token,
        dpi=raster_dpi,
        skip_vlm=False,
        status_callback=notify,
        layout_api=layout_api,
    )
    merged = summary.get("merged") or {}
    merged_path = page_dir / "final" / "merged.json"
    stage2 = page_dir / "stage2_crops"
    stage3 = page_dir / "stage3_ocr"

    ocr_payloads = _load_ocr_payloads(stage3)
    if ocr_payloads:
        pipe.recompute_merged_boxes_from_ocr_data(merged, ocr_payloads)
        merged_path.parent.mkdir(parents=True, exist_ok=True)
        merged_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")

    text_areas = _merged_to_text_areas(merged)
    page_size = merged.get("page_size") or {}
    crops = _load_crop_metas(stage2)
    text_area_regions = compute_text_area_regions(
        crops,
        page_size,
        title_block=text_areas.title_block,
        bom=text_areas.bom,
        revisions=text_areas.revisions,
        technical_requirements=text_areas.technical_requirements,
        additional_block=text_areas.additional_block,
    )

    coord_meta = {
        "page_size": page_size,
        "crops": crops,
        "ocr_data": ocr_payloads,
        "text_area_regions": text_area_regions,
    }
    coord_meta_path = text_root / "coord_meta.json"
    coord_meta_path.write_text(json.dumps(coord_meta, ensure_ascii=False, indent=2), encoding="utf-8")

    artifacts = {
        "text_output_dir": str(text_root),
        "text_coord_dir": str(page_dir),
        "text_merged_json": str(merged_path),
        "text_coord_meta": str(coord_meta_path),
        "title_block_json": str(merged_path),
    }
    return text_areas, artifacts
