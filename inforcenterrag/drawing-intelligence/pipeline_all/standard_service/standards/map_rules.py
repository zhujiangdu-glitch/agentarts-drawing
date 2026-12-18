"""候选条文映射为草稿规则（模式 B 第二阶段）。"""

from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Dict, List, Optional, Sequence
from uuid import uuid4

from drawing_review_service.audit.clients import LlmClient
from pipeline_shared.text_area import TEXT_AREA_LABELS
from drawing_review_service.rules.nl_rule_parse.field_library import fetch_template_fields
from standard_service.standards.models import DraftRule, StandardCandidate
from standard_service.standards.prompts import build_map_rules_system
from standard_service.standards.property_normalize import normalize_draft_property

logger = logging.getLogger(__name__)


def _catalog_lines_annotation() -> str:
    from drawing_review_service.models.annotation_targets import list_annotation_attributes

    return "\n".join(f"- {x['id']}: {x['label']}" for x in list_annotation_attributes())


def _catalog_lines_text() -> str:
    return "\n".join(f"- {k}: {v}" for k, v in TEXT_AREA_LABELS.items())


def _slice_reference_images(refs: list) -> list:
    """草稿说明图仅保留整节切片主图，不附带拆出的表/图资产。"""
    slice_refs = [r for r in refs if getattr(r, "label", "") == "slice"]
    if slice_refs:
        return slice_refs
    for r in refs:
        path = str(getattr(r, "path", "") or "").replace("\\", "/")
        if "/slices/" in path:
            return [r]
    return []


def _chunked(items: Sequence[Any], size: int) -> List[List[Any]]:
    n = max(int(size), 1)
    return [list(items[i : i + n]) for i in range(0, len(items), n)]


def _build_drafts_from_raw(
    raw: Dict[str, Any],
    *,
    by_id: Dict[str, StandardCandidate],
    standard_name: str,
    standard_id: str,
    source_filename: str,
) -> List[DraftRule]:
    drafts: List[DraftRule] = []
    fname = str(source_filename or "").strip()
    for item in raw.get("draft_rules") or []:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("candidate_id") or "")
        cand = by_id.get(cid)
        if cand is None:
            continue
        audit_prompt = str(item.get("audit_prompt") or "").strip()
        if not audit_prompt:
            continue
        positive_refs = _slice_reference_images(cand.reference_images)
        refs_for_rule = positive_refs[:1]
        rule_type = str(item.get("rule_type") or "")
        target = str(item.get("target_area_or_class") or "")
        grain = str(item.get("text_audit_grain") or "area").strip().lower()
        if grain not in ("area", "item"):
            grain = "area"
        if rule_type != "TEXT_AREA" or target not in ("title_block", "bom", "revisions"):
            grain = "area"
        prop = normalize_draft_property(
            item.get("property") or "",
            grain=grain,
            target=target,
        )

        drafts.append(
            DraftRule(
                draft_id=f"d_{uuid4().hex[:10]}",
                candidate_id=cid,
                name=str(item.get("name") or f"{standard_name}-{cand.section_key}"),
                rule_type=rule_type,
                target_area_or_class=target,
                audit_prompt=audit_prompt,
                severity=str(item.get("severity") or "WARNING").upper(),
                text_audit_grain=grain,
                property=prop,
                mapping_status="needs_review",
                positive_refs=refs_for_rule,
                provenance={
                    "standard_id": standard_id,
                    "standard_name": standard_name,
                    "source_filename": fname,
                    "section_key": cand.section_key,
                    "title_path": cand.title_path,
                    "slice_id": cand.slice_id,
                    "candidate_id": cid,
                    "clause_ref": cand.clause_ref,
                    "requirement_text": cand.requirement_text,
                },
            )
        )
        cand.mapping_status = "needs_review"
    return drafts


def _map_one_batch(
    batch: List[StandardCandidate],
    *,
    batch_idx: int,
    batch_total: int,
    standard_name: str,
    standard_id: str,
    llm: LlmClient,
    system: str,
    source_filename: str,
) -> List[DraftRule]:
    payload = [
        {
            "candidate_id": c.candidate_id,
            "clause_ref": c.clause_ref,
            "requirement_text": c.requirement_text,
            "applicability": c.applicability,
            "section_key": c.section_key,
            "title_path": c.title_path,
        }
        for c in batch
    ]
    user = (
        f"【标准名称】{standard_name}\n"
        f"【标准 ID】{standard_id}\n"
        f"【本批】{batch_idx}/{batch_total}（共 {len(batch)} 条候选，只映射本批）\n\n"
        f"【候选要求 JSON】\n{json.dumps(payload, ensure_ascii=False, indent=2)}"
    )
    t0 = time.perf_counter()
    try:
        raw = llm.chat_json(system, user)
    except Exception as e:
        logger.exception(
            "规则映射 LLM 失败 batch=%d/%d size=%d: %s",
            batch_idx,
            batch_total,
            len(batch),
            e,
        )
        return []
    by_id = {c.candidate_id: c for c in batch}
    drafts = _build_drafts_from_raw(
        raw,
        by_id=by_id,
        standard_name=standard_name,
        standard_id=standard_id,
        source_filename=source_filename,
    )
    logger.info(
        "规则映射批次完成 %d/%d: in=%d out=%d elapsed=%.1fs",
        batch_idx,
        batch_total,
        len(batch),
        len(drafts),
        time.perf_counter() - t0,
    )
    return drafts


def map_candidates_to_drafts(
    candidates: List[StandardCandidate],
    *,
    standard_name: str,
    standard_id: str,
    llm: LlmClient,
    source_filename: str = "",
    batch_size: int = 6,
    max_workers: int = 3,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
) -> List[DraftRule]:
    """将可执行候选分批并行映射为草稿规则，并附带切片图作正例参考。"""
    executable = [c for c in candidates if c.executable and c.mapping_status == "deferred"]
    if not executable:
        return []

    try:
        tb_fields = fetch_template_fields("", "title_block")
        title_block_fields = "\n".join(f"- {f}" for f in tb_fields) or "（字段库暂空，请填 __all__ 或留空）"
    except Exception:
        title_block_fields = "（字段库不可用，请填 __all__ 或留空）"
    system = build_map_rules_system(
        text_areas=_catalog_lines_text(),
        annotation_attrs=_catalog_lines_annotation(),
        title_block_fields=title_block_fields,
    )

    batches = _chunked(executable, batch_size)
    batch_total = len(batches)
    workers = min(max(int(max_workers), 1), batch_total)
    logger.info(
        "开始草稿规则映射: candidates=%d batches=%d batch_size=%d workers=%d",
        len(executable),
        batch_total,
        max(int(batch_size), 1),
        workers,
    )

    progress_lock = threading.Lock()
    done_batches = 0
    # 按批次顺序合并，保证草稿顺序稳定
    ordered: List[List[DraftRule]] = [[] for _ in range(batch_total)]

    def _bump(label: str) -> None:
        nonlocal done_batches
        with progress_lock:
            done_batches += 1
            cur = done_batches
        if on_progress:
            try:
                on_progress(cur, batch_total, label)
            except Exception:
                logger.debug("on_progress 回调失败", exc_info=True)

    def _run(idx: int, batch: List[StandardCandidate]) -> tuple[int, List[DraftRule]]:
        drafts = _map_one_batch(
            batch,
            batch_idx=idx + 1,
            batch_total=batch_total,
            standard_name=standard_name,
            standard_id=standard_id,
            llm=llm,
            system=system,
            source_filename=source_filename,
        )
        return idx, drafts

    if workers <= 1:
        for idx, batch in enumerate(batches):
            i, drafts = _run(idx, batch)
            ordered[i] = drafts
            _bump(f"batch {idx + 1}/{batch_total}")
    else:
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="std-map") as pool:
            futs = {pool.submit(_run, idx, batch): idx for idx, batch in enumerate(batches)}
            for fut in as_completed(futs):
                idx = futs[fut]
                try:
                    i, drafts = fut.result()
                    ordered[i] = drafts
                except Exception as e:
                    logger.exception("规则映射线程异常 batch=%d: %s", idx + 1, e)
                _bump(f"batch {idx + 1}/{batch_total}")

    drafts: List[DraftRule] = []
    for batch_drafts in ordered:
        drafts.extend(batch_drafts)

    for c in candidates:
        if c.applicability in ("FEATURE_GEOMETRY", "UNKNOWN_ANNOTATION") and c.mapping_status == "deferred":
            c.mapping_status = "archived"
        elif c.applicability == "DOCUMENT" and not c.executable:
            c.mapping_status = "archived"

    logger.info(
        "草稿规则映射完成: %d 条（candidates=%d batches=%d workers=%d）",
        len(drafts),
        len(executable),
        batch_total,
        workers,
    )
    return drafts
