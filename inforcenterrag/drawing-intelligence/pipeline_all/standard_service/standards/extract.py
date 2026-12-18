"""从标准切片抽取候选条文（模式 B 第一阶段）。"""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from uuid import uuid4

import requests

from drawing_review_service.config.openai_endpoint import OpenAICompatOptions
from drawing_review_service.config.retry import ApiRetryConfig
from drawing_review_service.config.token_pool import ApiTokenEntry
from standard_service.standards.models import ReferenceImage, StandardCandidate
from standard_service.standards.prompts import EXTRACT_CANDIDATES_SYSTEM, build_extract_user_text
from standard_service.standards.vlm_helper import vlm_chat_json

logger = logging.getLogger(__name__)

_SKIP_SECTION_PREFIXES = ("1", "2")


def _should_process_slice(entry: Dict[str, Any]) -> bool:
    if entry.get("content_empty"):
        return False
    key = str(entry.get("section_key") or "").strip()
    if key.split(".")[0] in _SKIP_SECTION_PREFIXES and key in ("1", "2"):
        return False
    title = str(entry.get("raw_title") or "")
    if any(x in title for x in ("范围", "规范性引用", "引用文件")):
        return False
    return True


def _resolve_image(slice_output_dir: Path, rel: str) -> str:
    if not rel:
        return ""
    p = slice_output_dir / rel
    return str(p.resolve()) if p.is_file() else ""


def _collect_reference_images(slice_output_dir: Path, entry: Dict[str, Any]) -> List[ReferenceImage]:
    refs: List[ReferenceImage] = []
    main = _resolve_image(slice_output_dir, str(entry.get("image") or ""))
    if main:
        refs.append(
            ReferenceImage(
                path=main,
                description=f"章节切片：{' / '.join(entry.get('title_path') or [])}",
                label="slice",
            )
        )
    for asset in entry.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        ap = _resolve_image(slice_output_dir, str(asset.get("image") or ""))
        if not ap:
            continue
        refs.append(
            ReferenceImage(
                path=ap,
                description=str(asset.get("caption") or asset.get("label_cn") or "标准附图"),
                asset_id=str(asset.get("asset_id") or ""),
                label=str(asset.get("label") or asset.get("label_cn") or ""),
            )
        )
    return refs


def _normalize_applicability(raw: str) -> str:
    key = (raw or "").strip().upper()
    allowed = {
        "TEXT_AREA",
        "ANNOTATION_ATTR",
        "DOCUMENT",
        "FEATURE_GEOMETRY",
        "UNKNOWN_ANNOTATION",
    }
    return key if key in allowed else "DOCUMENT"


def _finalize_candidate(
    entry: Dict[str, Any],
    item: Dict[str, Any],
    refs: List[ReferenceImage],
) -> StandardCandidate:
    applicability = _normalize_applicability(str(item.get("applicability") or ""))
    executable = bool(item.get("executable", False))
    reason = str(item.get("executable_reason") or "")

    if applicability in ("FEATURE_GEOMETRY", "UNKNOWN_ANNOTATION"):
        executable = False
        if not reason:
            reason = "图元特征或标注类别暂不支持自动审核，仅存档"
    elif applicability == "DOCUMENT":
        executable = False
        if not reason:
            reason = "文档说明性条文，不生成可执行规则"

    if executable:
        mapping_status = "deferred"
    elif applicability == "UNKNOWN_ANNOTATION":
        mapping_status = "archived"
    elif applicability == "FEATURE_GEOMETRY":
        mapping_status = "deferred"
    else:
        mapping_status = "archived"

    return StandardCandidate(
        candidate_id=f"c_{uuid4().hex[:10]}",
        slice_id=str(entry.get("slice_id") or ""),
        section_key=str(entry.get("section_key") or ""),
        title_path=list(entry.get("title_path") or []),
        clause_ref=str(item.get("clause_ref") or entry.get("raw_title") or ""),
        requirement_text=str(item.get("requirement_text") or ""),
        applicability=applicability,  # type: ignore[arg-type]
        executable=executable,
        executable_reason=reason,
        mapping_status=mapping_status,  # type: ignore[assignment]
        reference_images=refs,
        raw_extract=dict(item),
    )


def _is_auth_error(exc: BaseException) -> bool:
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        return exc.response.status_code in (401, 403)
    msg = str(exc).lower()
    return "401" in msg or "unauthorized" in msg or "403" in msg


def _extract_one_slice(
    entry: Dict[str, Any],
    *,
    base: Path,
    api_base_url: str,
    model_name: str,
    api_token: str,
    api_tokens: Optional[List[str]],
    api_token_entries: Optional[List[ApiTokenEntry]],
    timeout_sec: int,
    retry: Optional[ApiRetryConfig],
    openai_compat: Optional[OpenAICompatOptions],
    stop: threading.Event,
) -> Tuple[str, List[StandardCandidate], Optional[Exception]]:
    """返回 (status, candidates, error)。status: ok | skip | auth | fail。"""
    if stop.is_set():
        return "skip", [], None

    label = str(entry.get("section_key") or entry.get("slice_id") or "")
    refs = _collect_reference_images(base, entry)
    image_paths = [r.path for r in refs if r.path and Path(r.path).is_file()]
    if not image_paths:
        logger.warning("切片无可用图片，跳过: %s", entry.get("slice_id"))
        return "skip", [], None

    user_text = build_extract_user_text(
        title_path=list(entry.get("title_path") or []),
        section_key=str(entry.get("section_key") or ""),
        slice_id=str(entry.get("slice_id") or ""),
    )
    try:
        raw = vlm_chat_json(
            api_base_url=api_base_url,
            model_name=model_name,
            api_token=api_token,
            api_tokens=api_tokens,
            api_token_entries=api_token_entries,
            system_prompt=EXTRACT_CANDIDATES_SYSTEM,
            user_text=user_text,
            image_paths=image_paths[:6],
            timeout_sec=timeout_sec,
            retry=retry,
            openai_compat=openai_compat,
        )
    except Exception as e:
        if _is_auth_error(e):
            stop.set()
            return "auth", [], e
        logger.warning("切片抽取失败 %s: %s", entry.get("slice_id"), e)
        return "fail", [], None

    if stop.is_set():
        return "skip", [], None

    items = raw.get("candidates") or []
    if not isinstance(items, list):
        return "ok", [], None

    cands: List[StandardCandidate] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if not str(item.get("requirement_text") or "").strip():
            continue
        cands.append(_finalize_candidate(entry, item, refs))
    logger.info("切片抽取完成 %s (%s): %d 条", entry.get("slice_id"), label, len(cands))
    return "ok", cands, None


def extract_candidates_from_manifest(
    manifest: Dict[str, Any],
    slice_output_dir: Path,
    *,
    api_base_url: str,
    model_name: str,
    api_token: str = "",
    api_tokens: Optional[List[str]] = None,
    api_token_entries: Optional[List[ApiTokenEntry]] = None,
    timeout_sec: int = 180,
    retry: Optional[ApiRetryConfig] = None,
    openai_compat: Optional[OpenAICompatOptions] = None,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
    max_workers: int = 3,
) -> List[StandardCandidate]:
    """对 manifest 中可处理切片并行调用 VLM 抽取候选条文（并发上限 max_workers）。"""
    slices = manifest.get("slices") or []
    base = slice_output_dir.resolve()
    processable = [
        e for e in slices if isinstance(e, dict) and _should_process_slice(e)
    ]
    total = len(processable)
    if total == 0:
        logger.info("候选条文抽取完成: 0 条（无可处理切片）")
        return []

    workers = min(max(int(max_workers), 1), total)
    logger.info(
        "开始候选条文抽取: slices=%d workers=%d model=%s",
        total,
        workers,
        model_name,
    )

    stop = threading.Event()
    progress_lock = threading.Lock()
    completed = 0
    skipped = 0
    auth_error: Exception | None = None
    # 按原切片顺序收集，保证候选顺序稳定
    ordered: List[List[StandardCandidate]] = [[] for _ in range(total)]

    def _bump(label: str) -> None:
        nonlocal completed
        with progress_lock:
            completed += 1
            cur = completed
        if on_progress:
            try:
                on_progress(cur, total, label)
            except Exception:
                logger.debug("on_progress 回调失败", exc_info=True)

    def _run(idx: int, entry: Dict[str, Any]) -> Tuple[int, str, List[StandardCandidate], Optional[Exception]]:
        status, cands, err = _extract_one_slice(
            entry,
            base=base,
            api_base_url=api_base_url,
            model_name=model_name,
            api_token=api_token,
            api_tokens=api_tokens,
            api_token_entries=api_token_entries,
            timeout_sec=timeout_sec,
            retry=retry,
            openai_compat=openai_compat,
            stop=stop,
        )
        return idx, status, cands, err

    if workers <= 1:
        for idx, entry in enumerate(processable):
            label = str(entry.get("section_key") or entry.get("slice_id") or "")
            _i, status, cands, err = _run(idx, entry)
            if status == "auth":
                auth_error = err
                _bump(label)
                break
            if status in ("skip", "fail"):
                skipped += 1
            ordered[idx] = cands
            _bump(label)
    else:
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="std-extract") as pool:
            futs = {
                pool.submit(_run, idx, entry): idx
                for idx, entry in enumerate(processable)
            }
            for fut in as_completed(futs):
                idx = futs[fut]
                entry = processable[idx]
                label = str(entry.get("section_key") or entry.get("slice_id") or "")
                try:
                    _i, status, cands, err = fut.result()
                except Exception as e:
                    logger.warning("切片抽取线程异常 %s: %s", entry.get("slice_id"), e)
                    skipped += 1
                    _bump(label)
                    continue
                if status == "auth":
                    auth_error = err or auth_error
                    stop.set()
                    _bump(label)
                    # 其余未开始的任务会被 stop 短路；已在跑的会自然结束
                    continue
                if status in ("skip", "fail"):
                    skipped += 1
                ordered[idx] = cands
                _bump(label)

    if auth_error is not None:
        raise ValueError(
            "VLM API 鉴权失败 (401/403)。请设置有效的 VLM_API_TOKEN、LLM_API_TOKEN 或 VLM_API_KEY 环境变量，"
            "或在 drawing_review_service/config/default.yaml 中配置 llm/vlm.api_token。"
        ) from auth_error

    out: List[StandardCandidate] = []
    for batch in ordered:
        out.extend(batch)

    if not out and skipped > 0:
        logger.warning("候选条文抽取完成但无结果: 已处理切片均失败或跳过 (%d)", skipped)

    logger.info("候选条文抽取完成: %d 条（workers=%d）", len(out), workers)
    return out
