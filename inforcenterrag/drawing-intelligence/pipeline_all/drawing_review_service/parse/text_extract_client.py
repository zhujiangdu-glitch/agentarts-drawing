"""text-extract-service HTTP 客户端（优先异步 POST /v1/jobs + 轮询）。"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from drawing_review_service.config.loader import ReviewServiceConfig
from drawing_review_service.logging.job_context import job_logger
from drawing_review_service.models.schemas import TextAreaData

logger = logging.getLogger(__name__)

_TERMINAL = frozenset({"done", "failed"})


class TextExtractServiceError(RuntimeError):
    pass


def _parse_response(data: Dict[str, Any]) -> Tuple[TextAreaData, Dict[str, str], list[str]]:
    ta_raw = data.get("text_areas") or {}
    text_areas = TextAreaData(
        title_block=list(ta_raw.get("title_block") or []),
        bom=list(ta_raw.get("bom") or []),
        revisions=list(ta_raw.get("revisions") or []),
        technical_requirements=ta_raw.get("technical_requirements"),
        additional_block=list(ta_raw.get("additional_block") or []),
    )
    artifacts = dict(data.get("artifacts") or {})
    warnings = list(data.get("parse_warnings") or [])
    if data.get("error_message") and data.get("error_message") not in warnings:
        warnings.insert(0, str(data["error_message"]))
    return text_areas, artifacts, warnings


def call_text_extract_service(
    cfg: ReviewServiceConfig,
    image_path: str,
    output_dir: Path,
    *,
    job_id: str = "",
    job_label: str = "",
    raster_dpi: int = 150,
    poll_interval_sec: float = 2.0,
) -> Tuple[TextAreaData, Dict[str, str], list[str]]:
    """提交 text-extract 任务并轮询直至 done/failed（或 sync 一次返回）。

    Args:
        cfg: 审图服务配置（含 text_extract_base_url / timeout）。
        image_path: 待提取文本的图像/PDF 路径（同机共享盘）。
        output_dir: 服务端写入产物的目录。
        job_id: 任务 ID（可空）。
        job_label: 任务展示名（可空）。
        raster_dpi: 光栅化 DPI，写入 payload。
        poll_interval_sec: 异步轮询间隔（秒）。

    Returns:
        (text_areas, artifacts, warnings)：四块文本、产物路径、解析告警列表。

    Raises:
        TextExtractServiceError: 服务不可达、HTTP 错误、任务失败或超时。
    """
    base = cfg.text_extract_base_url.rstrip("/")
    submit_url = f"{base}/v1/jobs"
    log = job_logger(
        __name__,
        job_id=job_id or None,
        job_label=job_label or Path(image_path).name,
        stage="parse",
        track="text",
    )
    payload = {
        "image_path": str(Path(image_path).expanduser().resolve()),
        "output_dir": str(Path(output_dir).expanduser().resolve()),
        "job_id": job_id,
        "job_label": job_label or Path(image_path).name,
        "dpi": raster_dpi,
    }
    log.info("提交 text-extract 任务 %s", submit_url)
    try:
        r = requests.post(submit_url, json=payload, timeout=60)
    except requests.RequestException as e:
        raise TextExtractServiceError(f"text-extract-service 不可达: {e}") from e

    if r.status_code >= 400:
        detail = r.text[:500]
        try:
            detail = r.json().get("detail", detail)
        except Exception:
            pass
        raise TextExtractServiceError(f"text-extract-service HTTP {r.status_code}: {detail}")

    data = r.json()
    task_id = str(data.get("task_id") or job_id)
    status = str(data.get("status") or "")

    # 200：服务端 queue 关闭，已同步完成
    if r.status_code == 200 and status in _TERMINAL:
        log.info("text-extract 同步完成 status=%s", status)
        return _parse_response(data)

    # 202：异步，轮询 GET
    deadline = time.monotonic() + cfg.text_extract_timeout_sec
    last_status = status or "pending"
    while time.monotonic() < deadline:
        if status in _TERMINAL:
            log.info("text-extract 异步完成 task=%s status=%s", task_id[:8], status)
            if status == "failed" and not data.get("text_areas"):
                raise TextExtractServiceError(data.get("error_message") or "文本提取失败")
            return _parse_response(data)

        if last_status != status:
            log.info("text-extract 进行中 task=%s status=%s", task_id[:8], status)
            last_status = status

        time.sleep(poll_interval_sec)
        try:
            pr = requests.get(f"{base}/v1/jobs/{task_id}", timeout=30)
        except requests.RequestException as e:
            raise TextExtractServiceError(f"轮询 text-extract 失败: {e}") from e
        if pr.status_code == 404:
            raise TextExtractServiceError(f"text-extract 任务不存在: {task_id}")
        if pr.status_code >= 400:
            raise TextExtractServiceError(f"轮询 HTTP {pr.status_code}: {pr.text[:200]}")
        data = pr.json()
        status = str(data.get("status") or "")

    raise TextExtractServiceError(
        f"等待 text-extract 超时（{cfg.text_extract_timeout_sec}s）task={task_id} last={last_status}"
    )


def call_table_tag_service(
    cfg: ReviewServiceConfig,
    text_coord_dir: str | Path,
    *,
    job_id: str = "",
    job_label: str = "",
    write_stage4: bool = False,
    timeout_sec: float | None = None,
) -> Dict[str, Any]:
    """同步调用 text-extract ``POST /v1/table-tag``（仅 Stage4a）。"""
    base = cfg.text_extract_base_url.rstrip("/")
    url = f"{base}/v1/table-tag"
    payload = {
        "text_coord_dir": str(Path(text_coord_dir).expanduser().resolve()),
        "job_id": job_id,
        "job_label": job_label or "table-tag",
        "write_stage4": bool(write_stage4),
    }
    timeout = float(timeout_sec if timeout_sec is not None else cfg.text_extract_timeout_sec)
    log = job_logger(
        __name__,
        job_id=job_id or None,
        job_label=payload["job_label"],
        stage="parse",
        track="text",
    )
    log.info("提交 text-extract table-tag %s dir=%s", url, payload["text_coord_dir"])
    try:
        r = requests.post(url, json=payload, timeout=timeout)
    except requests.RequestException as e:
        raise TextExtractServiceError(f"text-extract-service 不可达: {e}") from e
    if r.status_code >= 400:
        detail = r.text[:500]
        try:
            detail = r.json().get("detail", detail)
        except Exception:
            pass
        raise TextExtractServiceError(f"table-tag HTTP {r.status_code}: {detail}")
    data = r.json() if r.content else {}
    if not isinstance(data, dict):
        raise TextExtractServiceError("table-tag 返回非 JSON 对象")
    return data


def call_table_extract_service(
    cfg: ReviewServiceConfig,
    text_coord_dir: str | Path,
    *,
    tags_by_crop: Optional[Dict[str, Any]] = None,
    job_id: str = "",
    job_label: str = "",
    timeout_sec: float | None = None,
    poll_interval_sec: float = 2.0,
) -> Dict[str, Any]:
    """调用 text-extract ``POST /v1/table-extract``（预设 tags → OCR+Stage4b）。

    queue 开启时服务端 202 入 ARQ，本函数轮询 ``GET /v1/jobs/{task_id}`` 直至终态。
    """
    import uuid

    base = cfg.text_extract_base_url.rstrip("/")
    url = f"{base}/v1/table-extract"
    # 始终唯一：gateway 默认会传固定 "table-extract-dir"，并发会互相覆盖 TaskStore
    submit_job_id = f"te_{uuid.uuid4().hex}"
    payload = {
        "text_coord_dir": str(Path(text_coord_dir).expanduser().resolve()),
        "tags_by_crop": tags_by_crop or {},
        "job_id": submit_job_id,
        "job_label": job_label or "table-extract",
    }
    total_timeout = float(timeout_sec if timeout_sec is not None else cfg.text_extract_timeout_sec)
    log = job_logger(
        __name__,
        job_id=submit_job_id or None,
        job_label=payload["job_label"],
        stage="parse",
        track="text",
    )
    log.info(
        "提交 text-extract table-extract %s dir=%s tags_n=%s",
        url,
        payload["text_coord_dir"],
        len(payload["tags_by_crop"] or {}),
    )
    try:
        r = requests.post(url, json=payload, timeout=min(60.0, total_timeout))
    except requests.RequestException as e:
        raise TextExtractServiceError(f"text-extract-service 不可达: {e}") from e
    if r.status_code >= 400:
        detail = r.text[:500]
        try:
            detail = r.json().get("detail", detail)
        except Exception:
            pass
        raise TextExtractServiceError(f"table-extract HTTP {r.status_code}: {detail}")
    data = r.json() if r.content else {}
    if not isinstance(data, dict):
        raise TextExtractServiceError("table-extract 返回非 JSON 对象")

    task_id = str(data.get("task_id") or submit_job_id)
    status = str(data.get("status") or "")

    # 200：队列关闭，已同步完成
    if r.status_code == 200 and status in _TERMINAL:
        log.info("table-extract 同步完成 status=%s", status)
        if status == "failed":
            raise TextExtractServiceError(data.get("error_message") or "table-extract 失败")
        return data

    # 202 / 非终态：轮询 GET /v1/jobs/{id}
    deadline = time.monotonic() + total_timeout
    last_status = status or "pending"
    while time.monotonic() < deadline:
        if status in _TERMINAL:
            log.info("table-extract 异步完成 task=%s status=%s", task_id[:12], status)
            if status == "failed":
                raise TextExtractServiceError(data.get("error_message") or "table-extract 失败")
            return data
        if last_status != status:
            log.info("table-extract 进行中 task=%s status=%s", task_id[:12], status)
            last_status = status
        time.sleep(poll_interval_sec)
        try:
            pr = requests.get(f"{base}/v1/jobs/{task_id}", timeout=30)
        except requests.RequestException as e:
            raise TextExtractServiceError(f"轮询 table-extract 失败: {e}") from e
        if pr.status_code == 404:
            raise TextExtractServiceError(f"table-extract 任务不存在: {task_id}")
        if pr.status_code >= 400:
            raise TextExtractServiceError(f"轮询 HTTP {pr.status_code}: {pr.text[:200]}")
        data = pr.json() if pr.content else {}
        if not isinstance(data, dict):
            raise TextExtractServiceError("轮询返回非 JSON 对象")
        status = str(data.get("status") or "")

    raise TextExtractServiceError(
        f"等待 table-extract 超时（{total_timeout:.0f}s）task={task_id} last={last_status}"
    )


def call_dwg_text_extract_service(
    cfg: ReviewServiceConfig,
    pdf_path: str,
    text_json_path: str,
    output_dir: Path,
    *,
    pages: list[int] | None = None,
    job_id: str = "",
    job_label: str = "",
    timeout_sec: float | None = None,
) -> Tuple[TextAreaData, Dict[str, str]]:
    """同步调用 text-extract ``POST /v1/dwg-text/extract``。"""
    base = cfg.text_extract_base_url.rstrip("/")
    url = f"{base}/v1/dwg-text/extract"
    payload = {
        "pdf_path": str(Path(pdf_path).expanduser().resolve()),
        "json_path": str(Path(text_json_path).expanduser().resolve()),
        "output_dir": str(Path(output_dir).expanduser().resolve()),
        "pages": pages or [1],
        "job_id": job_id,
        "job_label": job_label or Path(pdf_path).name,
    }
    timeout = float(timeout_sec if timeout_sec is not None else cfg.text_extract_timeout_sec)
    log = job_logger(
        __name__,
        job_id=job_id or None,
        job_label=payload["job_label"],
        stage="parse",
        track="text",
    )
    log.info("提交 dwg-text extract %s pdf=%s json=%s", url, pdf_path, text_json_path)
    try:
        r = requests.post(url, json=payload, timeout=timeout)
    except requests.RequestException as e:
        raise TextExtractServiceError(f"text-extract dwg-text 不可达: {e}") from e
    if r.status_code >= 400:
        detail = r.text[:500]
        try:
            detail = r.json().get("detail", detail)
        except Exception:
            pass
        raise TextExtractServiceError(f"dwg-text HTTP {r.status_code}: {detail}")
    data = r.json() if r.content else {}
    if not isinstance(data, dict):
        raise TextExtractServiceError("dwg-text 返回非 JSON 对象")
    ta, artifacts, _warnings = _parse_response(data)
    page_arts = dict(data.get("artifacts") or {})
    artifacts.update(page_arts)
    if data.get("elapsed_sec") is not None:
        artifacts["dwg_text_elapsed_sec"] = str(data.get("elapsed_sec"))
    return ta, artifacts


def call_prt_text_extract_service(
    cfg: ReviewServiceConfig,
    pdf_path: str,
    text_json_path: str,
    output_dir: Path,
    *,
    pages: list[int] | None = None,
    job_id: str = "",
    job_label: str = "",
    timeout_sec: float | None = None,
) -> Tuple[TextAreaData, Dict[str, str]]:
    """同步调用 text-extract ``POST /v1/prt-text/extract``。"""
    base = cfg.text_extract_base_url.rstrip("/")
    url = f"{base}/v1/prt-text/extract"
    payload = {
        "pdf_path": str(Path(pdf_path).expanduser().resolve()),
        "json_path": str(Path(text_json_path).expanduser().resolve()),
        "output_dir": str(Path(output_dir).expanduser().resolve()),
        "pages": pages or [1],
        "job_id": job_id,
        "job_label": job_label or Path(pdf_path).name,
    }
    timeout = float(timeout_sec if timeout_sec is not None else cfg.text_extract_timeout_sec)
    log = job_logger(
        __name__,
        job_id=job_id or None,
        job_label=payload["job_label"],
        stage="parse",
        track="text",
    )
    log.info("提交 prt-text extract %s pdf=%s json=%s", url, pdf_path, text_json_path)
    try:
        r = requests.post(url, json=payload, timeout=timeout)
    except requests.RequestException as e:
        raise TextExtractServiceError(f"text-extract prt-text 不可达: {e}") from e
    if r.status_code >= 400:
        detail = r.text[:500]
        try:
            detail = r.json().get("detail", detail)
        except Exception:
            pass
        raise TextExtractServiceError(f"prt-text HTTP {r.status_code}: {detail}")
    data = r.json() if r.content else {}
    if not isinstance(data, dict):
        raise TextExtractServiceError("prt-text 返回非 JSON 对象")
    ta, artifacts, _warnings = _parse_response(data)
    page_arts = dict(data.get("artifacts") or {})
    artifacts.update(page_arts)
    if data.get("elapsed_sec") is not None:
        artifacts["prt_text_elapsed_sec"] = str(data.get("elapsed_sec"))
    return ta, artifacts
