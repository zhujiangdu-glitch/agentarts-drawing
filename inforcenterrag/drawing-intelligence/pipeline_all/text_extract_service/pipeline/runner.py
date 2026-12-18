"""003 Layout→OCR→VLM 管线执行（text-extract-service 核心）。

上游：FastAPI ``/v1/extract/sync``、review-gateway ``text_extract_client``。
下游：``layout_ocr_vlm_pipeline.process_one_page``，产物落在 ``output_dir/text_coord/``。

契约类型来自 ``pipeline_shared``（6+ d）；gateway 旧 import 路径保留 shim。
"""

from __future__ import annotations

import importlib.util
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from drawing_review_service.logging.job_context import job_logger
from pipeline_shared.text_area import TextAreaData
from pipeline_shared.text_parse_status import assess_text_parse_outcome
from pipeline_shared.text_regions import compute_text_area_regions
from text_extract_service.config.loader import TextExtractServiceConfig
from text_extract_service.pipeline.vlm_retry import install_vlm_retry_on_demo


def _import_pipeline_module(script_path: Path) -> Any:
    """动态加载 pipeline 脚本（自定义 script 路径时的 fallback）。"""
    name = "layout_ocr_vlm_pipeline_003"
    spec = importlib.util.spec_from_file_location(name, script_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载 pipeline: {script_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _resolve_pipeline_module(cfg: TextExtractServiceConfig) -> Any:
    """优先包 import 规范模块；旧 shim 或自定义路径走动态加载。"""
    script = cfg.pipeline_script.resolve()
    canonical = (Path(__file__).resolve().parent / "layout_ocr_vlm_pipeline.py").resolve()
    # text_coord / assets 内 003 shim 均视为规范模块
    legacy_shims = {
        (cfg.pipeline_all / "text_coord/003_layout_ocr_vlm_pipeline.py").resolve(),
        (cfg.pipeline_all / "text_extract_service/assets/003_layout_ocr_vlm_pipeline.py").resolve(),
    }
    if script == canonical or script in legacy_shims:
        from text_extract_service.pipeline import layout_ocr_vlm_pipeline

        return layout_ocr_vlm_pipeline
    return _import_pipeline_module(script)


def _load_ocr_payloads(stage3_dir: Path) -> Dict[str, Any]:
    """读取 stage3_ocr/*_ocr.json，供坐标回写与 coord_meta。"""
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
    """读取 stage2_crops/*_meta.json（区域框与 crop_id）。"""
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
    """去掉 VLM 推断行（is_inferred），与 review-gateway 展示逻辑一致。"""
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


def unwrap_merged_payload(raw: Any) -> Dict[str, Any]:
    """兼容 structure_page_regions / 旧 pipeline 返回的 ``{"merged": {...}}`` 包装。"""
    if not isinstance(raw, dict):
        return {}
    if any(k in raw for k in ("title_block", "bom", "revisions", "technical_requirements", "additional_block")):
        return raw
    inner = raw.get("merged")
    if isinstance(inner, dict):
        return inner
    return raw


def _merged_to_text_areas(merged: Dict[str, Any]) -> TextAreaData:
    """final/merged.json → gateway 统一的 TextAreaData 结构。"""
    merged = unwrap_merged_payload(merged)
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


def run_text_extract(
    cfg: TextExtractServiceConfig,
    image_path: str,
    output_dir: Path,
    *,
    job_id: str = "",
    job_label: str = "",
    raster_dpi: Optional[int] = None,
    cad_text_json_path: Optional[str] = None,
    cad_page_index_0: int = 0,
    cad_ocr_force_paddle_regions: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """单页文本四块提取（Layout→OCR→打标→按标签抽取→整合）服务入口。

    上游：ARQ Worker ``run_text_extract`` / FastAPI sync；下游：``process_one_page``。
    写入 ``output_dir/text_coord/``；返回 status、text_areas、artifacts。
    table 先 VLM 打标再抽取，纯 other 跳过；note 固定技术要求；整合不改上游裁片结果。
    VLM 限流重试见 install_vlm_retry_on_demo；失败时 status=failed 且含 error。

    ``cad_text_json_path``：若提供，Stage3 用 CAD text.json 平替 PaddleOCR（DWG 文本轨）。
    ``cad_ocr_force_paddle_regions``：CAD 平替时仍强制 Paddle 的 region（如 PRT 的 note）。
    """
    log = job_logger(
        __name__,
        job_id=job_id or None,
        job_label=job_label or Path(image_path).name,
        stage="parse",
        track="text",
    )

    try:
        from models_cache.bootstrap import apply_models_cache

        apply_models_cache()
    except Exception:
        pass

    if not cfg.pipeline_script.is_file():
        raise FileNotFoundError(f"pipeline 脚本不存在: {cfg.pipeline_script}")

    image_path = str(Path(image_path).expanduser().resolve())
    output_dir = Path(output_dir).expanduser().resolve()
    dpi = raster_dpi or cfg.raster_dpi

    log.info("开始 Layout→OCR→VLM 提取 dpi=%s 输出=%s", dpi, output_dir)

    # --- 加载 pipeline 并打开 Layout/OCR/VLM 各阶段 ---
    pipe = _resolve_pipeline_module(cfg)
    pipe.VLM_BACKEND = "openai"
    pipe.RUN_LAYOUT = True
    pipe.RUN_OCR = True
    pipe.RUN_VLM = True
    pipe.RASTER_DPI = dpi

    vlm_demo = pipe._load_vlm_demo()
    vlm_demo.VLM_BACKEND = "openai"
    install_vlm_retry_on_demo(
        vlm_demo,
        retry=cfg.vlm_retry,
        api_tokens=cfg.vlm_api_tokens,
        api_token_entries=cfg.vlm_api_token_entries,
        log=log,
    )
    key_ids = [e.token_id for e in cfg.vlm_api_token_entries]
    log.info("VLM token 池共 %d 把: %s", len(key_ids), ", ".join(key_ids) or "(空)")

    api_base = cfg.vlm_api_base_url.rstrip("/")
    if not api_base.endswith(("/v1", "/v2")):
        api_base = f"{api_base}/v1" if api_base else api_base
    vlm_entry = cfg.pick_vlm_token_entry()
    api_token = vlm_entry.token
    log.info("VLM 初始 api_key=%s", vlm_entry.token_id or "(未配置)")

    text_root = output_dir / "text_coord"
    # 多页 CAD 时按页分子目录，与 dwg-text 调用方 page_001 约定对齐
    page_dir = text_root / f"page_{cad_page_index_0 + 1:03d}"
    page_dir.mkdir(parents=True, exist_ok=True)

    is_pdf = Path(image_path).suffix.lower() == ".pdf"
    src = pipe.RasterPageSource(
        path=image_path,
        page_index_0=int(cad_page_index_0) if is_pdf else 0,
        total_pages=1,
        is_pdf=is_pdf,
    )

    def notify(msg: str) -> None:
        log.info("%s", msg)

    layout_api = None
    layout_model = None
    from pipeline_shared.ai_model_client import default_layout_api

    layout_api = {
        "base_url": cfg.layout_api_base_url or default_layout_api().get("base_url"),
        "mode": cfg.layout_api_mode or "upload",
        "timeout_sec": cfg.layout_api_timeout_sec,
        "conf": None,
    }
    log.info("版面检测走 HTTP base_url=%s mode=%s", layout_api["base_url"], layout_api["mode"])
    use_cad_ocr = bool(cad_text_json_path)
    force_paddle_regions = [
        str(x).strip().lower()
        for x in (cad_ocr_force_paddle_regions or [])
        if str(x).strip()
    ]
    if use_cad_ocr:
        log.info(
            "OCR 平替=CAD text.json path=%s page=%s force_paddle=%s",
            cad_text_json_path,
            cad_page_index_0,
            force_paddle_regions or "[]",
        )
        # CAD 平替为主；若指定区域强制 Paddle（如 PRT note），仍需加载引擎
        ocr_engine = pipe.create_paddleocr_engine() if force_paddle_regions else None
    else:
        ocr_engine = pipe.create_paddleocr_engine()

    summary = pipe.process_one_page(
        src,
        page_dir,
        layout_model,
        ocr_engine,
        vlm_demo,
        api_base,
        cfg.vlm_model_name,
        api_token,
        dpi=dpi,
        skip_vlm=False,
        status_callback=notify,
        layout_api=layout_api,
        cad_text_json_path=cad_text_json_path,
        cad_ocr_force_paddle_regions=force_paddle_regions or None,
    )

    # --- 合并 OCR 坐标并生成 gateway 可消费的 coord_meta ---
    merged = summary.get("merged") or {}
    merged_path = page_dir / "final" / "merged.json"
    stage2 = page_dir / "stage2_crops"
    stage3 = page_dir / "stage3_ocr"

    ocr_payloads = _load_ocr_payloads(stage3)
    # 优先用内存 crop_metas（已含 tags）；否则读盘并按 merged.sources 补全
    crops = list(summary.get("crop_metas") or []) or _load_crop_metas(stage2)
    if ocr_payloads:
        pipe.recompute_merged_boxes_from_ocr_data(merged, ocr_payloads)
    # OCR 精炼后再扩 x（runner 二次 recompute 会覆盖管线内已扩结果，须在此再扩一次）
    pipe.expand_merged_bom_boxes_x_to_crop(merged, crops)
    # 无论是否二次绑框，均尝试 GB 缺键补全（受 PDF_TITLE_BLOCK_INFER_GB_KEYS 控制）
    from text_extract_service.pipeline.title_block_gb_key_infer import (
        apply_gb_key_infer_to_merged,
    )

    apply_gb_key_infer_to_merged(merged, ocr_data_by_crop=ocr_payloads or None)
    # DWG：CAD OCR 行上的字体/字号/颜色回绑到四块（对齐旧 enrich_title_block）
    if ocr_payloads:
        from text_extract_service.dwg_text.cad_as_ocr import enrich_merged_fonts_from_cad_ocr

        if enrich_merged_fonts_from_cad_ocr(merged, ocr_payloads):
            log.info("已从 CAD OCR 回绑字体字号颜色")
    merged_path.parent.mkdir(parents=True, exist_ok=True)
    merged_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")

    text_areas = _merged_to_text_areas(merged)
    page_size = merged.get("page_size") or {}
    src_by_cid = {
        str(s.get("crop_id") or ""): s
        for s in (merged.get("sources") or [])
        if isinstance(s, dict)
    }
    for crop in crops:
        cid = str(crop.get("crop_id") or "")
        src = src_by_cid.get(cid) or {}
        if not crop.get("tags") and src.get("tags"):
            crop["tags"] = list(src.get("tags") or [])
        if "ocr_skipped" not in crop and src.get("skipped"):
            # sources.skipped 多为跳过抽取；OCR 跳过以 ocr_data.skipped 为准
            pass
        ocr_block = ocr_payloads.get(cid) or {}
        if "ocr_skipped" not in crop:
            crop["ocr_skipped"] = bool(ocr_block.get("skipped"))
        if "extract_skipped" not in crop and cid in src_by_cid:
            crop["extract_skipped"] = bool(src.get("skipped"))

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
        "crop_tags": {
            str(c.get("crop_id") or ""): list(c.get("tags") or [])
            for c in crops
            if c.get("crop_id")
        },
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

    status, err = assess_text_parse_outcome(text_areas, artifacts)
    warnings: List[str] = []
    if err:
        warnings.append(err)

    log.info(
        "文本四块提取结束 status=%s title=%d bom=%d rev=%d tech=%s",
        status,
        len(text_areas.title_block),
        len(text_areas.bom),
        len(text_areas.revisions),
        len(text_areas.technical_requirements or []),
    )

    return {
        "status": status,
        "error_message": err,
        "parse_warnings": warnings,
        "text_areas": text_areas.to_dict(),
        "artifacts": artifacts,
        "coord_meta": coord_meta,
    }


def run_table_tag_only(
    cfg: TextExtractServiceConfig,
    text_coord_or_page: str | Path,
    *,
    job_id: str = "",
    job_label: str = "",
    write_stage4: bool = False,
) -> Dict[str, Any]:
    """仅 Stage4a 打标：复用已有 stage2_crops，不跑 layout/OCR/抽取。

    ``text_coord_or_page``：page_dir（含 stage2_crops）或 text_coord 根目录。
    """
    log = job_logger(
        __name__,
        job_id=job_id or None,
        job_label=job_label or "table-tag",
        stage="parse",
        track="text",
    )
    try:
        from models_cache.bootstrap import apply_models_cache

        apply_models_cache()
    except Exception:
        pass

    root = Path(text_coord_or_page).expanduser().resolve()
    pipe = _resolve_pipeline_module(cfg)
    pipe.VLM_BACKEND = "openai"
    page_dirs = pipe.resolve_page_dirs_for_table_tag(root)
    if not page_dirs:
        raise FileNotFoundError(f"未找到含 stage2_crops 的目录: {root}")

    vlm_demo = pipe._load_vlm_demo()
    vlm_demo.VLM_BACKEND = "openai"
    install_vlm_retry_on_demo(
        vlm_demo,
        retry=cfg.vlm_retry,
        api_tokens=cfg.vlm_api_tokens,
        api_token_entries=cfg.vlm_api_token_entries,
        log=log,
    )
    api_base = cfg.vlm_api_base_url.rstrip("/")
    if not api_base.endswith(("/v1", "/v2")):
        api_base = f"{api_base}/v1" if api_base else api_base
    api_token = cfg.pick_vlm_token_entry().token

    def notify(msg: str) -> None:
        log.info("%s", msg)

    all_crops: List[Dict[str, Any]] = []
    tags_by_crop: Dict[str, List[str]] = {}
    pages_out: List[Dict[str, Any]] = []
    fewshot_n = 0
    t0 = time.perf_counter()
    total_pages = len(page_dirs)
    for i, page_dir in enumerate(page_dirs):
        stage2 = page_dir / "stage2_crops"
        metas = pipe.load_crop_metas_from_stage2(stage2)
        if not metas:
            # 兼容 runner 内旧加载
            metas = _load_crop_metas(stage2)
        page_1 = i + 1
        # 从目录名 page_001 解析页码
        try:
            if page_dir.name.startswith("page_"):
                page_1 = int(page_dir.name.split("_", 1)[1])
        except Exception:
            pass
        notify(f"table-tag 页 {page_dir.name} crops={len(metas)}")
        stage4 = (page_dir / "stage4_vlm") if write_stage4 else None
        result = pipe.tag_crops_with_vlm(
            crop_metas=metas,
            stage2=stage2,
            vlm_demo=vlm_demo,
            api_base=api_base,
            model_name=cfg.vlm_model_name,
            api_token=api_token,
            page_1based=page_1,
            total_pages=max(total_pages, page_1),
            status_callback=notify,
            write_stage4_dir=stage4,
        )
        fewshot_n = int(result.get("fewshot_n") or 0)
        tags_by_crop.update(result.get("tags_by_crop") or {})
        for c in result.get("crops") or []:
            if isinstance(c, dict):
                c = dict(c)
                c["page_dir"] = str(page_dir)
                all_crops.append(c)
        pages_out.append(
            {
                "page_dir": str(page_dir),
                "page_1based": page_1,
                "stats": result.get("stats") or {},
                "crop_count": len(metas),
            }
        )

    from text_extract_service.pipeline.table_tag_fewshot import fewshot_enabled

    return {
        "status": "done",
        "error_message": "",
        "text_coord_or_page": str(root),
        "tags_by_crop": tags_by_crop,
        "crops": all_crops,
        "pages": pages_out,
        "fewshot_n": fewshot_n,
        "fewshot_enabled": fewshot_enabled(),
        "wall_sec": round(time.perf_counter() - t0, 3),
    }


def run_table_extract_with_tags(
    cfg: TextExtractServiceConfig,
    text_coord_or_page: str | Path,
    *,
    tags_by_crop: Optional[Dict[str, List[str]]] = None,
    job_id: str = "",
    job_label: str = "",
) -> Dict[str, Any]:
    """旁路结构化：复用 stage2_crops + 预设 tags，只跑 OCR + Stage4b。"""
    log = job_logger(
        __name__,
        job_id=job_id or None,
        job_label=job_label or "table-extract",
        stage="parse",
        track="text",
    )
    try:
        from models_cache.bootstrap import apply_models_cache

        apply_models_cache()
    except Exception:
        pass

    root = Path(text_coord_or_page).expanduser().resolve()
    pipe = _resolve_pipeline_module(cfg)
    pipe.VLM_BACKEND = "openai"
    page_dirs = pipe.resolve_page_dirs_for_table_tag(root)
    if not page_dirs:
        raise FileNotFoundError(f"未找到含 stage2_crops 的目录: {root}")

    vlm_demo = pipe._load_vlm_demo()
    vlm_demo.VLM_BACKEND = "openai"
    install_vlm_retry_on_demo(
        vlm_demo,
        retry=cfg.vlm_retry,
        api_tokens=cfg.vlm_api_tokens,
        api_token_entries=cfg.vlm_api_token_entries,
        log=log,
    )
    api_base = cfg.vlm_api_base_url.rstrip("/")
    if not api_base.endswith(("/v1", "/v2")):
        api_base = f"{api_base}/v1" if api_base else api_base
    api_token = cfg.pick_vlm_token_entry().token
    ocr_engine = pipe.create_paddleocr_engine()

    def notify(msg: str) -> None:
        log.info("%s", msg)

    preset = {
        str(k): [str(x) for x in (v or [])]
        for k, v in (tags_by_crop or {}).items()
    }
    merged_all: Dict[str, Any] = {
        "title_block": [],
        "bom": [],
        "revisions": [],
        "additional_block": [],
        "technical_requirements": [],
        "sources": [],
    }
    tags_out: Dict[str, List[str]] = {}
    pages_out: List[Dict[str, Any]] = []
    t0 = time.perf_counter()
    total_pages = len(page_dirs)
    for i, page_dir in enumerate(page_dirs):
        page_1 = i + 1
        try:
            if page_dir.name.startswith("page_"):
                page_1 = int(page_dir.name.split("_", 1)[1])
        except Exception:
            pass
        notify(f"table-extract 页 {page_dir.name}")
        result = pipe.extract_page_from_stage2(
            page_dir=page_dir,
            tags_by_crop=preset,
            ocr_engine=ocr_engine,
            vlm_demo=vlm_demo,
            api_base=api_base,
            model_name=cfg.vlm_model_name,
            api_token=api_token,
            page_1based=page_1,
            total_pages=max(total_pages, page_1),
            status_callback=notify,
        )
        tags_out.update(result.get("tags_by_crop") or {})
        page_merged = result.get("merged") or {}
        for key in (
            "title_block",
            "bom",
            "revisions",
            "additional_block",
            "technical_requirements",
            "sources",
        ):
            rows = page_merged.get(key)
            if isinstance(rows, list) and rows:
                merged_all[key].extend(rows)
        if page_merged.get("page_size") and not merged_all.get("page_size"):
            merged_all["page_size"] = page_merged.get("page_size")
        pages_out.append(
            {
                "page_dir": str(page_dir),
                "page_1based": page_1,
                "crop_count": len(result.get("crop_metas") or []),
            }
        )

    text_areas = _merged_to_text_areas(merged_all)
    return {
        "status": "done",
        "error_message": "",
        "text_coord_or_page": str(root),
        "tags_by_crop": tags_out,
        "text_areas": text_areas.to_dict(),
        "merged": merged_all,
        "pages": pages_out,
        "wall_sec": round(time.perf_counter() - t0, 3),
    }
