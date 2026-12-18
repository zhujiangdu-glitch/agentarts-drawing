"""调用 AuditDispatcher 执行规则审核（Phase 5 核心）。"""

from __future__ import annotations

from typing import Any, Dict, List

from audit_model_service.audit.clients import LlmClient, VlmClient
from audit_model_service.audit.dispatcher import AuditDispatcher
from audit_model_service.audit.example_merge import ExampleMergeConfig
from audit_model_service.config.loader import AuditModelServiceConfig
from drawing_review_service.logging.job_context import job_logger
from drawing_review_service.models.schemas import ReviewReport, UnifiedDrawingModel
from drawing_review_service.rules.registry import RuleRegistry


def run_audit(
    cfg: AuditModelServiceConfig,
    unified_drawing: Dict[str, Any],
    rule_ids: List[str],
    *,
    job_id: str = "",
    job_label: str = "",
) -> Dict[str, Any]:
    """对单页 unified_drawing 跑规则，返回 ReviewReport 字典。"""
    log = job_logger(
        __name__,
        job_id=job_id or None,
        job_label=job_label or None,
        stage="audit",
    )
    if not cfg.llm_api_tokens:
        raise ValueError("审核需要 LLM/VLM API Token")

    drawing = UnifiedDrawingModel.from_dict(unified_drawing)
    registry = RuleRegistry(cfg.rules_dir)
    llm = LlmClient(
        cfg.llm_api_base_url,
        cfg.llm_model_name,
        api_tokens=cfg.llm_api_tokens,
        api_token_entries=cfg.llm_api_token_entries,
        timeout_sec=cfg.llm_timeout_sec,
        retry=cfg.llm_retry,
        openai_compat=cfg.llm_openai_compat,
        provider=cfg.llm_provider,
    )
    vlm = VlmClient(
        cfg.vlm_api_base_url,
        cfg.vlm_model_name,
        api_tokens=cfg.vlm_api_tokens,
        api_token_entries=cfg.vlm_api_token_entries,
        timeout_sec=cfg.vlm_timeout_sec,
        retry=cfg.vlm_retry,
        openai_compat=cfg.vlm_openai_compat,
        provider=cfg.vlm_provider,
    )
    dispatcher = AuditDispatcher(
        registry,
        llm,
        vlm,
        vision_audit_max_workers=cfg.vision_audit_max_workers,
        example_merge_config=ExampleMergeConfig(
            enabled=cfg.vision_merge_examples,
            group_size=cfg.vision_merge_group_size,
            min_count_to_merge=cfg.vision_merge_min_count,
            max_total=cfg.vision_few_shot_max,
        ),
        few_shot_merge_cache_dir=cfg.few_shot_merge_cache_dir,
        reason_max_chars=cfg.reason_max_chars,
    )
    log.info("开始规则审核，共 %d 条", len(rule_ids))
    report: ReviewReport = dispatcher.run_rules(
        drawing, rule_ids, job_id=job_id, job_label=job_label
    )
    log.info("审核结束 overall=%s", report.overall_status)
    return report.to_dict()
