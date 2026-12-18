"""文本四块任务。页面先建任务再轮询，抽取在后台线程里跑。"""

from __future__ import annotations

import threading
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from drawing_recognize.activity import track
from drawing_recognize.agent import tool_payload
from drawing_recognize.paths import data_dir, to_data_relative
from drawing_recognize.tools.text_regions import extract_text_regions


class TextJobStore:
    """进程内任务表。状态只用页面会停止轮询的 ``DONE`` / ``FAILED``，以及进行中的 ``PARSING``。"""

    def __init__(self) -> None:
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()

    def create(self, *, file_path: str, page: int, source_filename: str) -> Dict[str, Any]:
        job_id = uuid.uuid4().hex
        job = {
            "job_id": job_id,
            "status": "PARSING",
            "error_message": "",
            "page_1based": int(page),
            "source_filename": source_filename,
            "file_path": file_path,
            "parse": None,
        }
        with self._lock:
            self._jobs[job_id] = job
        thread = threading.Thread(target=self._run, args=(job_id,), name=f"text-{job_id[:8]}", daemon=True)
        thread.start()
        return self.public_view(job)

    def get(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            job = self._jobs.get(job_id)
            return dict(job) if job else None

    def public_view(self, job: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "job_id": job["job_id"],
            "status": job["status"],
            "error_message": job.get("error_message") or "",
            "page_1based": job.get("page_1based") or 1,
            "source_filename": job.get("source_filename") or "",
        }

    def _update(self, job_id: str, **fields: Any) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job.update(fields)

    def _run(self, job_id: str) -> None:
        job = self.get(job_id)
        if job is None:
            return
        try:
            with track():
                payload = tool_payload(
                    extract_text_regions.invoke(
                        {"file_path": job["file_path"], "page": int(job["page_1based"])}
                    )
                )
        except Exception as exc:
            self._update(job_id, status="FAILED", error_message=str(exc), parse=None)
            return

        pipeline_status = str(payload.get("pipeline_status") or "").lower()
        if pipeline_status == "failed":
            message = ""
            warnings = payload.get("parse_warnings") or []
            if warnings:
                message = str(warnings[-1])
            self._update(job_id, status="FAILED", error_message=message or "文本提取失败", parse=payload)
            return
        self._update(job_id, status="DONE", error_message="", parse=payload)


text_jobs = TextJobStore()


def stage_upload(filename: str, content: bytes) -> Dict[str, Any]:
    """暂存上传文件，返回页面要求的 ``files[0].staged_path``。"""
    if not content:
        raise ValueError("上传文件为空")
    suffix = Path(filename or "upload").suffix.lower() or ".bin"
    upload_id = uuid.uuid4().hex
    folder = data_dir() / "staged" / upload_id
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"input{suffix}"
    path.write_bytes(content)
    media = "pdf" if suffix == ".pdf" or content[:5].startswith(b"%PDF-") else "image"
    return {
        "files": [
            {
                "filename": filename or path.name,
                "staged_path": to_data_relative(path),
                "media_type": media,
            }
        ]
    }
