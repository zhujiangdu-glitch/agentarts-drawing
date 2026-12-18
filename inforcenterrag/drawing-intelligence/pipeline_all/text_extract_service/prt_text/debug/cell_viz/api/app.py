"""PRT 单元格可视化服务 API（8093）。"""

from __future__ import annotations

import sys
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

_SERVICE_ROOT = Path(__file__).resolve().parents[1]
_PIPELINE_ALL = _SERVICE_ROOT.parents[3]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from text_extract_service.prt_text.debug.cell_viz.gateway_reader import (
    get_gateway_job,
    list_prt_gateway_jobs,
    resolve_gateway_base_url,
    resolve_gateway_jobs_dir,
)
from text_extract_service.prt_text.debug.cell_viz.jobs.manager import VizJobManager

DATA_DIR = _SERVICE_ROOT / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="PRT 单元格可视化", version="0.2.0")
_jobs = VizJobManager(DATA_DIR)

_WEB_DIR = _SERVICE_ROOT / "web"
if (_WEB_DIR / "static").is_dir():
    app.mount("/static", StaticFiles(directory=str(_WEB_DIR / "static")), name="static")


def _allowed_file_roots() -> list[Path]:
    roots = [
        DATA_DIR.resolve(),
        _PIPELINE_ALL.resolve(),
        resolve_gateway_jobs_dir(),
    ]
    gw_parent = resolve_gateway_jobs_dir().parent
    if gw_parent.is_dir():
        roots.append(gw_parent.resolve())
    return roots


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "service": "prt_cell_viz",
        "port_hint": 8093,
        "gateway_jobs_dir": str(resolve_gateway_jobs_dir()),
        "gateway_base_url": resolve_gateway_base_url(),
    }


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    html_path = _WEB_DIR / "index.html"
    if not html_path.is_file():
        raise HTTPException(status_code=404, detail="前端页面不存在")
    return HTMLResponse(html_path.read_text(encoding="utf-8"))


@app.get("/api/jobs")
def list_jobs(limit: int = 0) -> dict[str, Any]:
    return {"jobs": _jobs.list_jobs(limit=limit)}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    try:
        return _jobs.get_job(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="任务不存在") from exc


@app.get("/api/gateway/config")
def gateway_config() -> dict[str, Any]:
    return {
        "jobs_dir": str(resolve_gateway_jobs_dir()),
        "base_url": resolve_gateway_base_url(),
    }


@app.get("/api/gateway/jobs")
def list_gateway_prt_jobs(limit: int = 0, prefer_http: bool = False) -> dict[str, Any]:
    """8080 历史任务中 media_type=prt 的列表（默认同盘扫描 jobs 目录）。"""
    jobs = list_prt_gateway_jobs(limit=limit, prefer_http=prefer_http)
    return {"jobs": jobs, "count": len(jobs)}


@app.get("/api/gateway/jobs/{gateway_job_id}")
def get_gateway_prt_job(gateway_job_id: str) -> dict[str, Any]:
    try:
        return get_gateway_job(gateway_job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/gateway/jobs/{gateway_job_id}/visualize")
def visualize_gateway_job(gateway_job_id: str) -> dict[str, Any]:
    """从 8080 任务 cad_source 引用 PDF+text.json 并生成叠加图。"""
    try:
        return _jobs.import_from_gateway(gateway_job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


def _stem_key(name: str) -> str:
    return Path(name).stem


@app.post("/api/jobs/upload")
async def upload_job(
    pdf: UploadFile = File(...),
    table_json: UploadFile = File(...),
) -> dict[str, Any]:
    if not pdf.filename or not pdf.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="请上传 PDF 文件")
    if not table_json.filename or not table_json.filename.lower().endswith(".json"):
        raise HTTPException(status_code=400, detail="请上传 JSON 文件")
    pdf_bytes = await pdf.read()
    json_bytes = await table_json.read()
    if not pdf_bytes or not json_bytes:
        raise HTTPException(status_code=400, detail="文件为空")
    job = _jobs.create_job(pdf_bytes, pdf.filename, json_bytes, table_json.filename)
    _jobs.start_job(job["job_id"])
    return job


@app.post("/api/jobs/upload-batch")
async def upload_jobs_batch(files: list[UploadFile] = File(...)) -> dict[str, Any]:
    pdfs: dict[str, UploadFile] = {}
    jsons: dict[str, UploadFile] = {}
    for f in files:
        name = f.filename or ""
        lower = name.lower()
        key = _stem_key(name)
        if lower.endswith(".pdf"):
            pdfs[key] = f
        elif lower.endswith(".json"):
            jsons[key] = f

    common = sorted(set(pdfs) & set(jsons))
    unmatched_pdf = sorted(set(pdfs) - set(jsons))
    unmatched_json = sorted(set(jsons) - set(pdfs))
    if not common:
        raise HTTPException(
            status_code=400,
            detail=f"未能配对 PDF+JSON。PDF={list(pdfs)} JSON={list(jsons)}",
        )

    batch_id = uuid.uuid4().hex[:10]
    created: list[dict[str, Any]] = []
    for stem in common:
        pdf_f = pdfs[stem]
        json_f = jsons[stem]
        pdf_bytes = await pdf_f.read()
        json_bytes = await json_f.read()
        if not pdf_bytes or not json_bytes:
            continue
        job = _jobs.create_job(
            pdf_bytes,
            pdf_f.filename or f"{stem}.pdf",
            json_bytes,
            json_f.filename or f"{stem}.json",
            batch_id=batch_id,
        )
        _jobs.start_job(job["job_id"])
        created.append({
            "job_id": job["job_id"],
            "stem": job.get("stem") or stem,
            "status": job.get("status"),
            "batch_id": batch_id,
        })

    return {
        "batch_id": batch_id,
        "jobs": created,
        "paired": len(created),
        "unmatched_pdf": unmatched_pdf,
        "unmatched_json": unmatched_json,
    }


@app.post("/api/jobs/{job_id}/run")
def rerun_job(job_id: str) -> dict[str, Any]:
    try:
        return _jobs.start_job(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="任务不存在") from exc


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str) -> dict[str, str]:
    try:
        _jobs.delete_job(job_id)
        return {"status": "deleted", "job_id": job_id}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="任务不存在") from exc


@app.get("/api/files")
def serve_file(path: str) -> FileResponse:
    p = Path(path).expanduser().resolve()
    ok = False
    for root in _allowed_file_roots():
        try:
            p.relative_to(root)
            ok = True
            break
        except ValueError:
            continue
    if not ok:
        raise HTTPException(status_code=403, detail="路径不在允许范围内")
    if not p.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(
        str(p),
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate",
            "Pragma": "no-cache",
        },
    )
