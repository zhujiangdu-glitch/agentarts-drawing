"""DWG 单元格可视化任务管理：只跑 overlay，不跑 Layout/VLM。"""

from __future__ import annotations

import json
import queue
import shutil
import threading
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from text_extract_service.dwg_text.debug.cell_viz.gateway_reader import (
    cad_paths_for_gateway_job,
    get_gateway_job,
    load_layout_regions_by_page,
)
from text_extract_service.dwg_text.debug.cell_viz.overlay import render_dwg_overlays


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class VizJobManager:
    def __init__(self, data_dir: Path, *, workers: int = 4) -> None:
        self.data_dir = data_dir.resolve()
        self.jobs_dir = self.data_dir / "jobs"
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._run_queue: queue.Queue[str] = queue.Queue()
        self._worker_count = max(1, min(16, workers))
        self._workers: list[threading.Thread] = []
        for i in range(self._worker_count):
            t = threading.Thread(
                target=self._dispatch_loop,
                name=f"dwg-viz-worker-{i}",
                daemon=True,
            )
            t.start()
            self._workers.append(t)

    def _job_path(self, job_id: str) -> Path:
        return self.jobs_dir / job_id / "job.json"

    def _job_dir(self, job_id: str) -> Path:
        return self.jobs_dir / job_id

    def _read(self, job_id: str) -> dict[str, Any]:
        path = self._job_path(job_id)
        if not path.is_file():
            raise KeyError(job_id)
        return json.loads(path.read_text(encoding="utf-8"))

    def _write(self, job: dict[str, Any]) -> None:
        job_dir = self._job_dir(job["job_id"])
        job_dir.mkdir(parents=True, exist_ok=True)
        self._job_path(job["job_id"]).write_text(
            json.dumps(job, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _update(self, job_id: str, **fields: Any) -> dict[str, Any]:
        with self._lock:
            job = self._read(job_id)
            job.update(fields)
            job["updated_at"] = _utc_now()
            self._write(job)
            return job

    def _dispatch_loop(self) -> None:
        while True:
            job_id = self._run_queue.get()
            try:
                self._run_job_sync(job_id)
            finally:
                self._run_queue.task_done()

    def _run_job_sync(self, job_id: str) -> None:
        try:
            job = self._read(job_id)
            self._update(job_id, status="running", stage="visualize", error=None)
            pdf_path = Path(job["input"]["pdf"])
            json_path = Path(job["input"]["json"])
            out_dir = self._job_dir(job_id) / "output" / "viz"
            out_dir.mkdir(parents=True, exist_ok=True)
            layout_by_page: dict[int, list] = {}
            gateway_job_id = job.get("gateway_job_id")
            if gateway_job_id:
                try:
                    layout_by_page = load_layout_regions_by_page(str(gateway_job_id))
                except Exception:
                    layout_by_page = {}
            result = render_dwg_overlays(
                pdf_path,
                json_path,
                out_dir,
                layout_regions_by_page=layout_by_page or None,
            )
            if layout_by_page:
                result["layout_source"] = "gateway"
                result["gateway_job_id"] = gateway_job_id
                result["layout_pages"] = list(layout_by_page.keys())
            pages = result.get("pages") or []
            cell_n = 0
            table_n = 0
            for pg in pages:
                meta = (pg.get("viz_meta") or {}).get("cells") or {}
                cell_n += int(meta.get("cells_drawn") or 0)
                table_n += int(meta.get("tables_drawn") or 0)
            result["cell_count"] = cell_n
            result["table_count_drawn"] = table_n
            result["job_kind"] = "dwg_cell_viz"
            self._update(job_id, status="done", stage="done", result=result)
        except Exception as exc:
            self._update(
                job_id,
                status="failed",
                stage="failed",
                error=str(exc),
                traceback=traceback.format_exc(),
            )

    def create_job(
        self,
        pdf_bytes: bytes,
        pdf_name: str,
        json_bytes: bytes,
        json_name: str,
        *,
        batch_id: str | None = None,
        gateway_job_id: str | None = None,
    ) -> dict[str, Any]:
        job_id = uuid.uuid4().hex[:12]
        job_dir = self._job_dir(job_id)
        input_dir = job_dir / "input"
        input_dir.mkdir(parents=True, exist_ok=True)
        pdf_path = input_dir / Path(pdf_name).name
        json_path = input_dir / Path(json_name).name
        pdf_path.write_bytes(pdf_bytes)
        json_path.write_bytes(json_bytes)
        job = {
            "job_id": job_id,
            "job_kind": "dwg_cell_viz",
            "stem": Path(pdf_name).stem,
            "batch_id": batch_id,
            "gateway_job_id": gateway_job_id,
            "status": "pending",
            "stage": "queued",
            "created_at": _utc_now(),
            "updated_at": _utc_now(),
            "input": {
                "pdf": str(pdf_path.resolve()),
                "json": str(json_path.resolve()),
            },
            "error": None,
            "result": None,
        }
        self._write(job)
        return job

    def create_job_from_paths(
        self,
        pdf_path: Path,
        json_path: Path,
        *,
        gateway_job_id: str | None = None,
    ) -> dict[str, Any]:
        """引用 8080 cad_source 路径（不复制大文件）。"""
        pdf_path = pdf_path.expanduser().resolve()
        json_path = json_path.expanduser().resolve()
        if not pdf_path.is_file():
            raise FileNotFoundError(f"PDF 不存在: {pdf_path}")
        if not json_path.is_file():
            raise FileNotFoundError(f"text.json 不存在: {json_path}")

        job_id = uuid.uuid4().hex[:12]
        job = {
            "job_id": job_id,
            "job_kind": "dwg_cell_viz",
            "stem": json_path.stem,
            "batch_id": None,
            "gateway_job_id": gateway_job_id,
            "status": "pending",
            "stage": "queued",
            "created_at": _utc_now(),
            "updated_at": _utc_now(),
            "input": {
                "pdf": str(pdf_path),
                "json": str(json_path),
                "source": "gateway_ref",
            },
            "error": None,
            "result": None,
        }
        self._write(job)
        return job

    def import_from_gateway(self, gateway_job_id: str) -> dict[str, Any]:
        gw = get_gateway_job(gateway_job_id)
        pdf_path, json_path = cad_paths_for_gateway_job(gateway_job_id)
        job = self.create_job_from_paths(
            pdf_path,
            json_path,
            gateway_job_id=gateway_job_id,
        )
        job["gateway_meta"] = {
            "display_name": gw.get("display_name"),
            "cell_count_upstream": gw.get("cell_count_upstream"),
            "layout_assignment": gw.get("layout_assignment"),
        }
        self._write(job)
        self.start_job(job["job_id"])
        return self._read(job["job_id"])

    def start_job(self, job_id: str) -> dict[str, Any]:
        self._update(job_id, status="pending", stage="queued", error=None, result=None)
        self._run_queue.put(job_id)
        return self._read(job_id)

    def list_jobs(self, limit: int = 0) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for path in sorted(
            self.jobs_dir.glob("*/job.json"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        ):
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
                result = job.get("result") or {}
                items.append({
                    "job_id": job.get("job_id"),
                    "job_kind": job.get("job_kind"),
                    "status": job.get("status"),
                    "stage": job.get("stage"),
                    "created_at": job.get("created_at"),
                    "updated_at": job.get("updated_at"),
                    "stem": job.get("stem") or result.get("stem"),
                    "batch_id": job.get("batch_id"),
                    "gateway_job_id": job.get("gateway_job_id"),
                    "error": job.get("error"),
                    "cell_count": result.get("cell_count"),
                    "page_count": result.get("page_count"),
                })
            except Exception:
                continue
            if limit > 0 and len(items) >= limit:
                break
        return items

    def get_job(self, job_id: str) -> dict[str, Any]:
        return self._read(job_id)

    def delete_job(self, job_id: str) -> None:
        job_dir = self._job_dir(job_id)
        if not job_dir.is_dir():
            raise KeyError(job_id)
        shutil.rmtree(job_dir)
