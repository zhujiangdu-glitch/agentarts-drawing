"""Gateway 任务级 CAD 解析产物幂等缓存（标注轨 / 文本轨共享）。"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any, List, Optional, Sequence

from drawing_review_service.parse.cad_source_client import (
    CadParseArtifacts,
    CadSourceServiceClient,
    CadSourceServiceError,
    client_from_review_config,
)

logger = logging.getLogger(__name__)

_READY_NAME = ".ready.json"
_LOCK_NAME = ".cad_parse.lock"


def _ready_marker(work_dir: Path) -> Path:
    return work_dir / _READY_NAME


def _lock_path(work_dir: Path) -> Path:
    return work_dir / _LOCK_NAME


def _artifacts_complete(work_dir: Path) -> bool:
    pdf = work_dir / "drawing.pdf"
    dims = work_dir / "dimensions.json"
    text = work_dir / "text.json"
    return pdf.is_file() and dims.is_file() and text.is_file()


def _normalize_model_paths(
    model_path: Optional[str | Path] = None,
    model_paths: Optional[Sequence[str | Path]] = None,
) -> List[str]:
    out: List[str] = []
    seen: set[str] = set()
    for raw in list(model_paths or []) + ([model_path] if model_path else []):
        if raw is None:
            continue
        p = str(Path(raw).expanduser().resolve())
        if p and p not in seen:
            seen.add(p)
            out.append(p)
    return out


def _load_ready(
    work_dir: Path,
    *,
    source_path: str = "",
    model_paths: Optional[List[str]] = None,
) -> Optional[CadParseArtifacts]:
    marker = _ready_marker(work_dir)
    if not marker.is_file() or not _artifacts_complete(work_dir):
        return None
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except Exception:
        return None
    if source_path:
        cached_src = str(data.get("source_path") or "")
        cached_models = [str(p) for p in (data.get("model_paths") or []) if str(p).strip()]
        if not cached_models:
            legacy = str(data.get("model_path") or "")
            if legacy:
                cached_models = [legacy]
        if cached_src != str(source_path) or cached_models != list(model_paths or []):
            return None
    return CadParseArtifacts(
        parse_job_id=str(data.get("parse_job_id") or ""),
        work_dir=work_dir,
        pdf_path=work_dir / "drawing.pdf",
        dimensions_json_path=work_dir / "dimensions.json",
        text_json_path=work_dir / "text.json" if (work_dir / "text.json").is_file() else None,
        page_count=int(data.get("page_count") or 1),
        source_format=str(data.get("source_format") or "DWG"),
        status=str(data.get("status") or "succeeded"),
        elapsed_sec=float(data.get("elapsed_sec") or 0.0),
    )


def _write_ready(
    art: CadParseArtifacts,
    *,
    source_path: str = "",
    model_paths: Optional[List[str]] = None,
) -> None:
    marker = _ready_marker(art.work_dir)
    paths = list(model_paths or [])
    payload = {
        "parse_job_id": art.parse_job_id,
        "page_count": art.page_count,
        "source_format": art.source_format,
        "status": art.status,
        "source_path": source_path,
        "model_paths": paths,
        "model_path": paths[0] if paths else "",
        "written_at": time.time(),
        "elapsed_sec": float(getattr(art, "elapsed_sec", 0) or 0.0),
    }
    marker.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _acquire_lock(lock: Path, *, timeout_sec: float = 900.0) -> bool:
    lock.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            return True
        except FileExistsError:
            if _artifacts_complete(lock.parent):
                return False
            time.sleep(0.5)
    raise CadSourceServiceError(f"等待 CAD 解析锁超时: {lock}")


def _release_lock(lock: Path) -> None:
    try:
        lock.unlink(missing_ok=True)
    except Exception:
        pass


def ensure_cad_artifacts(
    work_dir: Path,
    source_path: str | Path,
    review_cfg: Any,
    *,
    cad_client: Optional[CadSourceServiceClient] = None,
    model_path: Optional[str | Path] = None,
    model_paths: Optional[Sequence[str | Path]] = None,
    pages: Optional[str] = None,
    job_label: str = "",
    source_format: str = "",
) -> CadParseArtifacts:
    """确保 cad_source 三产物就绪；已存在则跳过 POST。"""
    work_dir = Path(work_dir).expanduser().resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    src = Path(source_path)
    src_resolved = str(src.expanduser().resolve())
    model_paths_resolved = _normalize_model_paths(model_path, model_paths)
    fmt = str(source_format or src.suffix.lstrip(".") or "").strip().upper()

    cached = _load_ready(work_dir, source_path=src_resolved, model_paths=model_paths_resolved)
    if cached is not None:
        logger.info("复用 CAD 解析产物 dir=%s job=%s", work_dir, cached.parse_job_id)
        return cached

    client = cad_client or client_from_review_config(review_cfg, source_format=fmt)
    if client is None:
        raise CadSourceServiceError(
            "未配置 CAD 解析服务（cad_parse_service.enabled/base_url"
            + ("/prt_base_url" if fmt == "PRT" else "")
            + "）"
        )
    lock = _lock_path(work_dir)
    got_lock = _acquire_lock(lock)
    try:
        cached = _load_ready(work_dir, source_path=src_resolved, model_paths=model_paths_resolved)
        if cached is not None:
            return cached
        if not got_lock:
            cached = _load_ready(work_dir, source_path=src_resolved, model_paths=model_paths_resolved)
            if cached is not None:
                return cached
            raise CadSourceServiceError("CAD 解析产物未就绪且无法获取锁")

        # 兜底：送 CAD 前再尝试旁路解密（staging 已解则 inspect 为明文，几乎无额外成本）
        cad_source = source_path
        try:
            from drawing_review_service.parse.file_crypto_client import (
                client_from_review_config as file_crypto_client_from_config,
                maybe_decrypt_staged_file,
            )

            if file_crypto_client_from_config(review_cfg) is not None:
                crypto_meta = maybe_decrypt_staged_file(review_cfg, Path(source_path))
                cad_source = crypto_meta.get("staged_path") or source_path
                if crypto_meta.get("encrypted"):
                    logger.info(
                        "file_crypto before CAD cipher=%s plain=%s decrypt_ms=%s",
                        crypto_meta.get("ciphertext_path"),
                        cad_source,
                        crypto_meta.get("decrypt_ms"),
                    )
        except Exception as e:
            if bool(getattr(review_cfg, "file_crypto_enabled", False)):
                raise CadSourceServiceError(f"送 CAD 前文件解密失败: {e}") from e
            logger.warning("file_crypto before CAD skipped: %s", e)

        t0 = time.perf_counter()
        art = client.parse_and_download(
            cad_source,
            work_dir,
            model_paths=model_paths_resolved,
            pages=pages,
            job_label=job_label or Path(source_path).name,
        )
        art.elapsed_sec = round(max(float(getattr(art, "elapsed_sec", 0) or 0), time.perf_counter() - t0), 3)
        _write_ready(art, source_path=src_resolved, model_paths=model_paths_resolved)
        return art
    finally:
        if got_lock:
            _release_lock(lock)
