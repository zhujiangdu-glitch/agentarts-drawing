"""读取 8080 review-gateway 历史任务（PRT 筛选）。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Optional

import requests

from text_extract_service.dwg_text.layout_assign import detections_to_layout_regions

_PIPELINE_ALL = Path(__file__).resolve().parents[4]
_GATEWAY_SVC = _PIPELINE_ALL / "drawing_review_service"


def resolve_gateway_jobs_dir() -> Path:
    raw = (
        os.environ.get("CELL_VIZ_GATEWAY_JOBS_DIR")
        or os.environ.get("GATEWAY_JOBS_DIR")
        or ""
    ).strip()
    if raw:
        p = Path(raw).expanduser()
        return p.resolve() if p.is_absolute() else (_PIPELINE_ALL / p).resolve()
    return (_GATEWAY_SVC / "data" / "jobs").resolve()


def resolve_gateway_base_url() -> str:
    return (
        os.environ.get("CELL_VIZ_GATEWAY_BASE_URL")
        or os.environ.get("GATEWAY_BASE_URL")
        or "http://127.0.0.1:8080"
    ).rstrip("/")


def _is_prt_job(data: dict[str, Any]) -> bool:
    mt = str(data.get("media_type") or "").strip().lower()
    if mt == "prt":
        return True
    src = str(data.get("source_filename") or data.get("source_path") or "").lower()
    return src.endswith(".prt")


def _cad_source_dir(job_dir: Path) -> Path:
    return job_dir / "parse" / "cad_source"


def resolve_page_structure_dir(job_dir: Path, page_index: int = 0) -> Path | None:
    """PRT 文本结构化产物：parse/text/page_XXX/structure/tables/。"""
    text_root = job_dir / "parse" / "text"
    if not text_root.is_dir():
        return None
    preferred = text_root / f"page_{page_index + 1:03d}" / "structure" / "tables"
    if preferred.is_dir():
        return preferred
    flat = text_root / "structure" / "tables"
    if flat.is_dir():
        return flat
    for p in sorted(text_root.glob("page_*/structure/tables")):
        if p.is_dir():
            return p
    return None
def resolve_page_layout_dir(job_dir: Path, page_index: int = 0) -> Path | None:
    """PRT/DWG 文本产物在 parse/text/page_XXX/layout/（Layout 兜底时）。"""
    text_root = job_dir / "parse" / "text"
    if not text_root.is_dir():
        return None
    preferred = text_root / f"page_{page_index + 1:03d}" / "layout"
    if preferred.is_dir():
        return preferred
    flat = text_root / "layout"
    if flat.is_dir():
        return flat
    for p in sorted(text_root.glob("page_*/layout")):
        if p.is_dir():
            return p
    return None


def _read_assignment_summary(job_dir: Path) -> dict[str, Any]:
    layout_dir = resolve_page_layout_dir(job_dir)
    if not layout_dir:
        return {}
    assign_path = layout_dir / "assignment.json"
    if not assign_path.is_file():
        return {}
    try:
        a = json.loads(assign_path.read_text(encoding="utf-8"))
        return {
            "cell_total": a.get("cell_total"),
            "assigned_count": a.get("assigned_count"),
            "unassigned_count": a.get("unassigned_count"),
            "region_count": a.get("region_count"),
        }
    except Exception:
        return {}


def enrich_layout_regions_with_classify(
    layout_dir: Path,
    regions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """把 structure/tables/tableN/classify.json 的打标结果挂到 layout 区域上。"""
    if not regions:
        return regions
    tables_root = layout_dir.parent / "structure" / "tables"
    if not tables_root.is_dir():
        return regions
    for reg in regions:
        ri = reg.get("region_index")
        if ri is None:
            continue
        cls_path = tables_root / f"table{int(ri)}" / "classify.json"
        if not cls_path.is_file():
            continue
        try:
            cls = json.loads(cls_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        tags = list(cls.get("tags") or [])
        labels = list(cls.get("tag_labels") or [])
        if not labels and tags:
            from text_extract_service.dwg_text.structure_runner import tags_to_display_labels

            labels = tags_to_display_labels(tags)
        reg["tags"] = tags
        reg["tag_labels"] = labels
        if cls.get("confidence") is not None and reg.get("confidence") is None:
            reg["confidence"] = cls.get("confidence")
        if cls.get("method"):
            reg["classify_method"] = cls.get("method")
        if cls.get("reason"):
            reg["classify_reason"] = str(cls.get("reason") or "")[:80]
    return regions


def load_layout_regions_from_dir(layout_dir: Path, *, page_index: int = 0) -> list[dict[str, Any]]:
    """从 8080 layout 产物读取 table/note 区域（PDF pt）。"""
    assign_path = layout_dir / "assignment.json"
    regions: list[dict[str, Any]] = []
    if assign_path.is_file():
        try:
            data = json.loads(assign_path.read_text(encoding="utf-8"))
            if int(data.get("page_index", page_index)) != page_index:
                return []
            for i, r in enumerate(data.get("regions") or []):
                rect = r.get("layout_pdf_rect") or r.get("pdf_rect")
                if not rect or len(rect) < 4:
                    continue
                regions.append({
                    "region_index": int(r.get("region_index", i)),
                    "region_type": str(r.get("region_type") or "table"),
                    "pdf_rect": [float(v) for v in rect[:4]],
                    "confidence": r.get("layout_confidence"),
                    "cell_count": r.get("cell_count"),
                })
            for j, r in enumerate(data.get("empty_regions") or []):
                rect = r.get("layout_pdf_rect") or r.get("pdf_rect")
                if not rect or len(rect) < 4:
                    continue
                regions.append({
                    "region_index": int(r.get("region_index", len(regions) + j)),
                    "region_type": str(r.get("region_type") or "table"),
                    "pdf_rect": [float(v) for v in rect[:4]],
                    "confidence": r.get("layout_confidence"),
                    "cell_count": 0,
                    "empty": True,
                })
        except Exception:
            regions = []

    if not regions:
        det_path = layout_dir / "detections.json"
        if det_path.is_file():
            try:
                data = json.loads(det_path.read_text(encoding="utf-8"))
                if int(data.get("page_index", page_index)) != page_index:
                    return []
                regions = detections_to_layout_regions(
                    data.get("detections") or [],
                    page_index=page_index,
                    page_w_pt=float(data.get("page_w_pt") or 595),
                    page_h_pt=float(data.get("page_h_pt") or 842),
                    page_w_px=int(data.get("width_px") or 1),
                    page_h_px=int(data.get("height_px") or 1),
                    include_note=True,
                )
            except Exception:
                regions = []

    return enrich_layout_regions_with_classify(layout_dir, regions)


def load_layout_regions_for_gateway_job(
    job_id: str,
    *,
    page_index: int = 0,
) -> list[dict[str, Any]]:
    jobs_dir = resolve_gateway_jobs_dir()
    layout_dir = resolve_page_layout_dir(jobs_dir / job_id, page_index)
    if not layout_dir:
        return []
    return load_layout_regions_from_dir(layout_dir, page_index=page_index)


def load_layout_regions_by_page(job_id: str) -> dict[int, list[dict[str, Any]]]:
    jobs_dir = resolve_gateway_jobs_dir()
    job_dir = jobs_dir / job_id
    text_root = job_dir / "parse" / "text"
    out: dict[int, list[dict[str, Any]]] = {}
    if not text_root.is_dir():
        layout_dir = resolve_page_layout_dir(job_dir)
        if layout_dir:
            out[0] = load_layout_regions_from_dir(layout_dir, page_index=0)
        return out
    for page_layout in sorted(text_root.glob("page_*/layout")):
        name = page_layout.parent.name
        if not name.startswith("page_"):
            continue
        try:
            pi = int(name.split("_", 1)[1]) - 1
        except (IndexError, ValueError):
            pi = 0
        regions = load_layout_regions_from_dir(page_layout, page_index=pi)
        if regions:
            out[pi] = regions
    if not out:
        layout_dir = text_root / "layout"
        if layout_dir.is_dir():
            regions = load_layout_regions_from_dir(layout_dir, page_index=0)
            if regions:
                out[0] = regions
    return out


def _artifact_status(job_dir: Path) -> dict[str, Any]:
    cad = _cad_source_dir(job_dir)
    pdf = cad / "drawing.pdf"
    text = cad / "text.json"
    dims = cad / "dimensions.json"
    layout_dir = resolve_page_layout_dir(job_dir)
    layout_assign = (layout_dir / "assignment.json") if layout_dir else Path()
    merged = job_dir / "parse" / "text" / "page_001" / "final" / "merged.json"
    if not merged.is_file():
        merged = job_dir / "parse" / "text" / "final" / "merged.json"
    overlay_assigned = (layout_dir / "overlay_assigned.png") if layout_dir else Path()
    layout_vis = (layout_dir / "layout_vis.png") if layout_dir else Path()
    cell_count = 0
    if text.is_file():
        try:
            raw = json.loads(text.read_text(encoding="utf-8"))
            for page in raw.get("pages") or []:
                if page.get("cells"):
                    cell_count += len(page.get("cells") or [])
                for tbl in page.get("tables") or []:
                    cell_count += len(tbl.get("cells") or [])
        except Exception:
            pass
    assign_summary: dict[str, Any] = _read_assignment_summary(job_dir)
    return {
        "cad_source_dir": str(cad) if cad.is_dir() else "",
        "has_pdf": pdf.is_file(),
        "has_text_json": text.is_file(),
        "has_dimensions_json": dims.is_file(),
        "cad_ready": pdf.is_file() and text.is_file(),
        "pdf_path": str(pdf.resolve()) if pdf.is_file() else "",
        "text_json_path": str(text.resolve()) if text.is_file() else "",
        "cell_count_upstream": cell_count,
        "layout_assignment": assign_summary,
        "has_merged": merged.is_file(),
        "merged_path": str(merged.resolve()) if merged.is_file() else "",
        "has_overlay_assigned": overlay_assigned.is_file() if overlay_assigned else False,
        "has_layout_vis": layout_vis.is_file() if layout_vis else False,
        "layout_dir": str(layout_dir.resolve()) if layout_dir else "",
    }


def _summarize_job(job_dir: Path, data: dict[str, Any]) -> dict[str, Any]:
    arts = _artifact_status(job_dir)
    ps = data.get("parse_status") or {}
    return {
        "gateway_job_id": data.get("job_id") or job_dir.name,
        "task_name": data.get("task_name") or "",
        "display_name": data.get("display_name") or data.get("source_filename") or job_dir.name,
        "source_filename": data.get("source_filename") or "",
        "media_type": data.get("media_type") or "prt",
        "status": data.get("status"),
        "created_at": data.get("created_at"),
        "updated_at": data.get("updated_at"),
        "parse_status": ps,
        "work_dir": str(job_dir.resolve()),
        **arts,
    }


def list_prt_jobs_from_disk(*, limit: int = 0) -> list[dict[str, Any]]:
    jobs_dir = resolve_gateway_jobs_dir()
    if not jobs_dir.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for job_dir in sorted(jobs_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if not job_dir.is_dir():
            continue
        job_json = job_dir / "job.json"
        if not job_json.is_file():
            continue
        try:
            data = json.loads(job_json.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not _is_prt_job(data):
            continue
        items.append(_summarize_job(job_dir, data))
        if limit > 0 and len(items) >= limit:
            break
    return items


def list_prt_jobs_from_http(*, limit: int = 0, timeout: float = 15.0) -> list[dict[str, Any]]:
    base = resolve_gateway_base_url()
    try:
        resp = requests.get(f"{base}/api/jobs", timeout=timeout)
        resp.raise_for_status()
        rows = resp.json()
    except Exception:
        return []
    if not isinstance(rows, list):
        return []
    items: list[dict[str, Any]] = []
    jobs_dir = resolve_gateway_jobs_dir()
    for row in rows:
        if not isinstance(row, dict):
            continue
        if str(row.get("media_type") or "").lower() != "prt":
            continue
        jid = str(row.get("job_id") or "")
        job_dir = jobs_dir / jid if jid else Path()
        if job_dir.is_dir() and (job_dir / "job.json").is_file():
            try:
                data = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
                items.append(_summarize_job(job_dir, data))
            except Exception:
                items.append({**row, "gateway_job_id": jid, "cad_ready": False})
        else:
            items.append({
                "gateway_job_id": jid,
                "task_name": row.get("task_name"),
                "display_name": row.get("display_name") or row.get("source_filename"),
                "source_filename": row.get("source_filename"),
                "media_type": "prt",
                "status": row.get("status"),
                "created_at": row.get("created_at"),
                "parse_status": row.get("parse_status"),
                "cad_ready": False,
                "remote_only": True,
            })
        if limit > 0 and len(items) >= limit:
            break
    return items


def list_prt_gateway_jobs(*, limit: int = 0, prefer_http: bool = False) -> list[dict[str, Any]]:
    if prefer_http:
        http_items = list_prt_jobs_from_http(limit=limit)
        if http_items:
            return http_items
    return list_prt_jobs_from_disk(limit=limit)


def get_gateway_job(job_id: str) -> dict[str, Any]:
    jobs_dir = resolve_gateway_jobs_dir()
    job_dir = jobs_dir / job_id
    job_json = job_dir / "job.json"
    if not job_json.is_file():
        raise KeyError(f"8080 任务不存在: {job_id}")
    data = json.loads(job_json.read_text(encoding="utf-8"))
    if not _is_prt_job(data):
        raise ValueError(f"非 PRT 任务: {job_id}")
    detail = _summarize_job(job_dir, data)
    parse_dir = job_dir / "parse"
    layout_dir = resolve_page_layout_dir(job_dir)
    detail["artifacts"] = {
        "cad_pdf": detail.get("pdf_path") or "",
        "cad_text_json": detail.get("text_json_path") or "",
        "layout_vis": str((layout_dir / "layout_vis.png").resolve())
        if layout_dir and (layout_dir / "layout_vis.png").is_file()
        else "",
        "overlay_assigned": str((layout_dir / "overlay_assigned.png").resolve())
        if layout_dir and (layout_dir / "overlay_assigned.png").is_file()
        else "",
        "assignment_json": str((layout_dir / "assignment.json").resolve())
        if layout_dir and (layout_dir / "assignment.json").is_file()
        else "",
        "detections_json": str((layout_dir / "detections.json").resolve())
        if layout_dir and (layout_dir / "detections.json").is_file()
        else "",
        "merged_json": detail.get("merged_path") or "",
    }
    detail["layout_regions"] = load_layout_regions_by_page(job_id)
    return detail


def cad_paths_for_gateway_job(job_id: str) -> tuple[Path, Path]:
    detail = get_gateway_job(job_id)
    if not detail.get("cad_ready"):
        raise FileNotFoundError(
            f"任务 {job_id} 缺少 cad_source（drawing.pdf / text.json），请先完成 8080 解析"
        )
    return Path(detail["pdf_path"]), Path(detail["text_json_path"])
