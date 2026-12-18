# -*- coding: utf-8 -*-
"""[职责] 规则同作用域语义关系判定（方案 A）。

上游：check_nl_rule_overlap 在字面不全等时调用；下游复用 nl_rule_parse.llm_client.chat_json。
策略：同包同 scope 全量候选（NL / 结构化正文）→ 分批 LLM → 汇总 same/overlap/conflict。
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Optional, Sequence

from drawing_review_service.rules.nl_overlap_semantic_prompt import (
    NL_OVERLAP_SEMANTIC_SYSTEM_PROMPT,
    build_nl_overlap_semantic_user_prompt,
)

logger = logging.getLogger(__name__)

VALID_RELATIONS = frozenset({"same", "overlap", "complement", "conflict", "unrelated"})
# 产品侧会展示 / 汇总的关系
REPORT_RELATIONS = frozenset({"same", "overlap", "conflict"})

ChatJsonFn = Callable[..., Dict[str, Any]]


def load_nl_overlap_semantic_settings(raw_cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """从 gateway 合并配置读取语义检测参数。

    配置键（``nl_overlap`` 段）：
    - semantic_enabled：灰度开关（默认 False）
    - batch_size：每批 existing 条数（默认 8）
    - confidence_min：低于此置信度丢弃（默认 0.75）
    - batch_concurrency：预留；当前实现串行（默认 1）

    也可直接传入已展开的 settings 字典（含 semantic_enabled / batch_size 等键）。
    """
    raw = raw_cfg or {}
    if "semantic_enabled" in raw or "batch_size" in raw or "confidence_min" in raw:
        root = raw
        ui: Dict[str, Any] = {}
    else:
        root = raw.get("nl_overlap") or {}
        ui = raw.get("ui") or {}
    # ui.nl_overlap_semantic_enabled 可作别名，便于与其它 ui 开关并列
    enabled = root.get("semantic_enabled")
    if enabled is None:
        enabled = ui.get("nl_overlap_semantic_enabled", False)
    batch_size = int(root.get("batch_size") or 8)
    if batch_size < 1:
        batch_size = 1
    conf_min = float(root.get("confidence_min") if root.get("confidence_min") is not None else 0.75)
    concurrency = int(root.get("batch_concurrency") or 1)
    return {
        "semantic_enabled": bool(enabled),
        "batch_size": batch_size,
        "confidence_min": max(0.0, min(1.0, conf_min)),
        "batch_concurrency": max(1, concurrency),
    }


def _normalize_item(raw: Any, *, known_ids: Sequence[str]) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    rid = str(raw.get("rule_id") or "").strip()
    if not rid:
        return None
    rel = str(raw.get("relation") or "").strip().lower()
    if rel not in VALID_RELATIONS:
        return None
    try:
        conf = float(raw.get("confidence") if raw.get("confidence") is not None else 0.0)
    except (TypeError, ValueError):
        conf = 0.0
    conf = max(0.0, min(1.0, conf))
    reason = str(raw.get("reason_zh") or raw.get("reason") or "").strip()
    return {
        "rule_id": rid,
        "relation": rel,
        "confidence": conf,
        "reason_zh": reason,
        "_known": rid in set(known_ids),
    }


def parse_semantic_response(
    raw: Dict[str, Any],
    *,
    peer_ids: Sequence[str],
) -> List[Dict[str, Any]]:
    """解析 LLM JSON，按 peer_ids 对齐；缺项记为 unrelated 低置信。"""
    items_raw = raw.get("items") if isinstance(raw, dict) else None
    if not isinstance(items_raw, list):
        items_raw = []
    by_id: Dict[str, Dict[str, Any]] = {}
    for it in items_raw:
        norm = _normalize_item(it, known_ids=peer_ids)
        if not norm:
            continue
        by_id[norm["rule_id"]] = {
            "rule_id": norm["rule_id"],
            "relation": norm["relation"],
            "confidence": norm["confidence"],
            "reason_zh": norm["reason_zh"],
        }
    out: List[Dict[str, Any]] = []
    for rid in peer_ids:
        if rid in by_id:
            out.append(by_id[rid])
        else:
            out.append(
                {
                    "rule_id": rid,
                    "relation": "unrelated",
                    "confidence": 0.0,
                    "reason_zh": "模型未返回该条，按无关处理",
                }
            )
    return out


def classify_nl_relations_batched(
    *,
    candidate_prompt: str,
    scope_label: str,
    peers: Sequence[Dict[str, Any]],
    batch_size: int = 8,
    chat_json_fn: Optional[ChatJsonFn] = None,
) -> Dict[str, Any]:
    """对同 scope 已有 NL 分批做关系分类，返回全量 items + 错误信息。

    peers 项需含 rule_id / name / audit_prompt。字面全等应由调用方提前短路，不入本函数。
    """
    peer_list = [dict(p) for p in (peers or []) if str((p or {}).get("rule_id") or "").strip()]
    if not peer_list:
        return {"items": [], "errors": [], "batches": 0}

    if chat_json_fn is None:
        from drawing_review_service.rules.nl_rule_parse.llm_client import chat_json

        chat_json_fn = chat_json

    size = max(1, int(batch_size or 8))
    all_items: List[Dict[str, Any]] = []
    errors: List[str] = []
    batches = 0
    for i in range(0, len(peer_list), size):
        chunk = peer_list[i : i + size]
        batches += 1
        peer_ids = [str(p.get("rule_id") or "").strip() for p in chunk]
        user_prompt = build_nl_overlap_semantic_user_prompt(
            candidate_prompt=candidate_prompt,
            scope_label=scope_label,
            peers=chunk,
        )
        try:
            raw = chat_json_fn(
                NL_OVERLAP_SEMANTIC_SYSTEM_PROMPT,
                user_prompt,
                label="nl_overlap_semantic",
                source_text=candidate_prompt,
            )
            all_items.extend(parse_semantic_response(raw if isinstance(raw, dict) else {}, peer_ids=peer_ids))
        except Exception as e:  # noqa: BLE001 — 单批失败不拖垮整次检查
            msg = f"batch@{i}: {e}"
            logger.warning("nl_overlap semantic LLM failed: %s", msg)
            errors.append(msg)
            # 标记 llm_failed，供上层回退为「同作用域弱冲突」，避免 401/超时后静默放行
            for rid in peer_ids:
                all_items.append(
                    {
                        "rule_id": rid,
                        "relation": "unrelated",
                        "confidence": 0.0,
                        "reason_zh": "语义判定失败，已回退弱冲突提示",
                        "llm_failed": True,
                    }
                )

    return {"items": all_items, "errors": errors, "batches": batches}


def filter_reportable_relations(
    items: Sequence[Dict[str, Any]],
    *,
    confidence_min: float = 0.75,
) -> List[Dict[str, Any]]:
    """保留 same/overlap/conflict 且置信度达标的项。"""
    thr = float(confidence_min)
    out: List[Dict[str, Any]] = []
    for it in items or []:
        rel = str(it.get("relation") or "").strip().lower()
        if rel not in REPORT_RELATIONS:
            continue
        try:
            conf = float(it.get("confidence") or 0.0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < thr:
            continue
        out.append(dict(it))
    return out
