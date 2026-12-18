"""识图单轨解析（复用 parse/ 现网逻辑）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Tuple

from drawing_review_service.config.loader import ReviewServiceConfig
from drawing_review_service.models.schemas import TextAreaData, UnifiedDrawingModel
from drawing_review_service.parse.dimension_client import (
    DimensionServiceClient,
    DimensionServiceConfig,
)
from drawing_review_service.parse.input_resolver import ResolvedPage
from drawing_review_service.parse.orchestrator import parse_annotations_only, parse_text_only
from drawing_review_service.parse.page_orientation import normalize_page_orientation
from drawing_review_service.parse.summary import build_parse_summary

_CAD_MEDIA = frozenset({"dwg", "prt"})


def _dimension_client(cfg: ReviewServiceConfig) -> DimensionServiceClient | None:
    if cfg.skip_dimension_parse or not cfg.dimension_service_enabled:
        return None
    return DimensionServiceClient(
        DimensionServiceConfig(
            base_url=str(cfg.dimension_service_base_url or ""),
            timeout_sec=int(cfg.dimension_service_timeout_sec or 900),
            save_artifacts=bool(cfg.dimension_service_save_artifacts),
        )
    )


def _page_from_meta(job_meta: Dict[str, Any]) -> Tuple[ResolvedPage, Path]:
    """使用创建任务时已光栅化的路径（与审图 Job 一致，轨内不再 resolve_pages）。"""
    work = Path(job_meta["work_dir"])
    source = str(job_meta.get("source_path") or "")
    raster = str(job_meta.get("raster_path") or job_meta.get("image_path") or "")
    media = str(job_meta.get("media_type") or "image")
    page_1 = int(job_meta.get("page_1based") or 1)
    total = int(job_meta.get("total_pages") or 1)
    if not raster:
        raise ValueError("缺少 raster_path/image_path")
    rp = Path(raster).expanduser().resolve()
    if not rp.is_file():
        raise FileNotFoundError(f"栅格/源文件不存在: {rp}")
    return (
        ResolvedPage(
            raster_path=str(rp),
            source_path=source or str(rp),
            page_index_0=max(0, page_1 - 1),
            total_pages=total,
            is_pdf=media == "pdf",
            media_type=media,
        ),
        work,
    )


def _orientation_for_parse(
    cfg: ReviewServiceConfig,
    job_meta: Dict[str, Any],
    page: ResolvedPage,
    parse_track_dir: Path,
    media: str,
) -> Tuple[str, Dict[str, str]]:
    """DWG/PRT 不对源文件做方向校正（与审图 Job 一致）。"""
    if media in _CAD_MEDIA:
        src = str(job_meta.get("source_path") or page.source_path or page.raster_path)
        return src, {}
    result = normalize_page_orientation(
        page.raster_path,
        parse_track_dir,
        review_cfg=cfg,
        job_id=job_meta.get("recognition_id"),
        job_label=job_meta.get("source_filename"),
    )
    return result.parse_image_path, dict(result.artifacts)


def _parse_work_dir(work: Path, parse_track_dir: Path, media: str) -> Path:
    """CAD 两轨共享 work/parse/cad_source（ensure_cad_artifacts 锁）。"""
    if media in _CAD_MEDIA:
        root = work / "parse"
        root.mkdir(parents=True, exist_ok=True)
        return root
    return parse_track_dir


def _display_image_path(art: Dict[str, str], fallback: str, media: str) -> str:
    if media in _CAD_MEDIA:
        for key in ("parse_image_path", "preview_png", "cad_pdf_path", "image_path"):
            raw = art.get(key)
            if not raw:
                continue
            p = Path(str(raw)).expanduser()
            if p.is_file() and p.suffix.lower() not in (".dwg", ".prt"):
                return str(p.resolve())
        return fallback
    return str(art.get("parse_image_path") or fallback)


def run_text_track(cfg: ReviewServiceConfig, job_meta: Dict[str, Any]) -> Dict[str, Any]:
    if cfg.skip_text_parse:
        raise RuntimeError("文本轨被配置 skip_text_parse 跳过")
    if job_meta.get("media_type") in ("dwg", "prt") and not cfg.text_extract_enabled:
        raise RuntimeError(f"{job_meta.get('media_type')} 文本轨需要 text_extract_service.enabled=true")

    page, work = _page_from_meta(job_meta)
    media = str(job_meta.get("media_type") or page.media_type)
    parse_track_dir = work / "parse" / "text"
    parse_track_dir.mkdir(parents=True, exist_ok=True)
    parse_image, orient_art = _orientation_for_parse(cfg, job_meta, page, parse_track_dir, media)
    parse_work = _parse_work_dir(work, parse_track_dir, media)
    prt_paths = list(job_meta.get("prt_model_paths") or [])
    prt_primary = str(job_meta.get("prt_model_path") or (prt_paths[0] if prt_paths else ""))

    text_areas, art = parse_text_only(
        parse_image,
        parse_work,
        llm_api_base=cfg.llm_api_base_url,
        llm_model=cfg.llm_model_name,
        llm_token=cfg.pick_llm_token(),
        review_cfg=cfg,
        job_id=str(job_meta.get("recognition_id") or ""),
        job_label=str(job_meta.get("source_filename") or ""),
        media_type=media,
        source_path=str(job_meta.get("source_path") or page.source_path),
        prt_model_path=prt_primary,
        prt_model_paths=prt_paths or None,
        page_1based=int(job_meta.get("page_1based") or page.page_1based),
    )
    art.update(orient_art)
    display_image = _display_image_path(art, parse_image, media)
    art.setdefault("parse_image_path", display_image)
    drawing = UnifiedDrawingModel(
        drawing_id=str(job_meta.get("recognition_id") or "")[:12],
        image_path=display_image,
        text_areas=text_areas,
        annotations=[],
        parse_artifacts=art,
    )
    return build_parse_summary(drawing)


def run_annotation_track(cfg: ReviewServiceConfig, job_meta: Dict[str, Any]) -> Dict[str, Any]:
    dim = _dimension_client(cfg)
    if dim is None:
        raise RuntimeError("标注轨需要 dimension_service.enabled=true")

    page, work = _page_from_meta(job_meta)
    media = str(job_meta.get("media_type") or page.media_type)
    parse_track_dir = work / "parse" / "annotation"
    parse_track_dir.mkdir(parents=True, exist_ok=True)
    parse_image, orient_art = _orientation_for_parse(cfg, job_meta, page, parse_track_dir, media)
    parse_work = _parse_work_dir(work, parse_track_dir, media)
    prt_paths = list(job_meta.get("prt_model_paths") or [])
    prt_primary = str(job_meta.get("prt_model_path") or (prt_paths[0] if prt_paths else ""))

    annotations, art = parse_annotations_only(
        parse_image,
        parse_work,
        dimension_client=dim,
        job_id=str(job_meta.get("recognition_id") or ""),
        job_label=str(job_meta.get("source_filename") or ""),
        media_type=media,
        source_path=str(job_meta.get("source_path") or page.source_path),
        prt_model_path=prt_primary,
        prt_model_paths=prt_paths or None,
        page_1based=int(job_meta.get("page_1based") or page.page_1based),
        review_cfg=cfg,
    )
    art.update(orient_art)
    display_image = _display_image_path(art, parse_image, media)
    art.setdefault("parse_image_path", display_image)
    drawing = UnifiedDrawingModel(
        drawing_id=str(job_meta.get("recognition_id") or "")[:12],
        image_path=display_image,
        text_areas=TextAreaData(),
        annotations=annotations,
        parse_artifacts=art,
    )
    return build_parse_summary(drawing)
