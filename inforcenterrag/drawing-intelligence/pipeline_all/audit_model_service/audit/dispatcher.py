"""混合规则分发器：按 rule_type 分派到文本 LLM 或标注 VLM pipeline。"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import List, Optional

from audit_model_service.audit.clients import LlmClient, VlmClient, clip_audit_result
from audit_model_service.audit.example_merge import ExampleMergeConfig
from audit_model_service.audit.text_pipeline import run_text_audit
from audit_model_service.audit.vision_pipeline import run_vision_audit
from drawing_review_service.logging.job_context import job_logger
from drawing_review_service.models.schemas import AuditResult, ReviewReport, RuleDefinition, RuleType, UnifiedDrawingModel
from drawing_review_service.models.rule_model import NaturalLanguageRule, RuleCategory
from drawing_review_service.rules.registry import RuleRegistry
from drawing_review_service.rules.packages import RulePackageStore

logger = logging.getLogger(__name__)


def _apply_modification_suggestion(result: AuditResult, rule: RuleDefinition) -> AuditResult:
    suggestion = (rule.modification_suggestion or "").strip()
    if result.audit_status == "FAIL" and suggestion:
        result.modification_suggestion = suggestion
        result.audit_summary = suggestion
    return result


class AuditDispatcher:
    def __init__(
        self,
        registry: RuleRegistry,
        llm: LlmClient,
        vlm: VlmClient,
        *,
        vision_audit_max_workers: int = 4,
        example_merge_config: ExampleMergeConfig | None = None,
        few_shot_merge_cache_dir: Path | None = None,
        reason_max_chars: int = 150,
    ) -> None:
        self.registry = registry
        self.packages = RulePackageStore(registry.rules_dir)
        self.llm = llm
        self.vlm = vlm
        self.vision_audit_max_workers = max(int(vision_audit_max_workers), 1)
        self.example_merge_config = example_merge_config or ExampleMergeConfig()
        self.few_shot_merge_cache_dir = few_shot_merge_cache_dir
        self.reason_max_chars = max(0, int(reason_max_chars))

    def _finalize(self, result: AuditResult, rule: RuleDefinition) -> AuditResult:
        return clip_audit_result(
            _apply_modification_suggestion(self._enrich_result(result, rule), rule),
            self.reason_max_chars,
        )

    def _package_name(self, package_id: str) -> str:
        pkg = self.packages.get_package(package_id or "all_rules")
        return pkg["name"] if pkg else (package_id or "全部规则")

    def _enrich_result(self, result: AuditResult, rule: RuleDefinition) -> AuditResult:
        pid = rule.package_id or "all_rules"
        result.package_id = pid
        result.package_name = self._package_name(pid)
        return result

    def run_rules(
        self,
        drawing: UnifiedDrawingModel,
        rule_ids: List[str],
        *,
        job_id: Optional[str] = None,
        job_label: Optional[str] = None,
    ) -> ReviewReport:
        log = job_logger(__name__, job_id=job_id, job_label=job_label, stage="audit")
        results: List[AuditResult] = []
        for rid in rule_ids:
            rule = self.registry.get_rule(rid)
            if rule is None:
                log.warning("规则不存在 rule_id=%s", rid)
                results.append(
                    AuditResult(
                        rule_id=rid,
                        rule_name=rid,
                        rule_type="UNKNOWN",
                        target="",
                        severity="ERROR",
                        audit_status="FAIL",
                        issue_list=[],
                        raw_response=f"规则不存在: {rid}",
                    )
                )
                continue
            if not rule.enabled:
                continue
            if getattr(rule, "rule_category", None) == RuleCategory.STRUCTURED or not isinstance(
                rule, NaturalLanguageRule
            ):
                log.info("跳过结构化规则（模型审核不处理） rule_id=%s", rid)
                continue
            try:
                if rule.rule_type == RuleType.TEXT_AREA:
                    result = self._finalize(run_text_audit(rule, drawing, self.llm), rule)
                elif rule.rule_type == RuleType.KNOWN_ANNOTATION:
                    result = self._finalize(
                        run_vision_audit(
                            rule,
                            drawing,
                            self.vlm,
                            max_workers=self.vision_audit_max_workers,
                            merge_cfg=self.example_merge_config,
                            merge_cache_root=self.few_shot_merge_cache_dir,
                            rules_dir=self.registry.rules_dir,
                        ),
                        rule,
                    )
                else:
                    continue
                results.append(result)
                log.info(
                    "规则「%s」审核完成：%s（耗时 %.1fs）",
                    rule.name,
                    result.audit_status,
                    result.elapsed_sec,
                )
            except Exception as e:
                log.exception("规则执行异常 rule_id=%s: %s", rule.rule_id, e)
                results.append(
                    clip_audit_result(
                        self._enrich_result(
                            AuditResult(
                                rule_id=rule.rule_id,
                                rule_name=rule.name,
                                rule_type=rule.rule_type.value,
                                target=rule.target_area_or_class,
                                severity=rule.severity.value if hasattr(rule.severity, "value") else str(rule.severity),
                                audit_status="FAIL",
                                issue_list=[],
                                audit_summary=f"规则执行失败: {e}",
                                raw_response=str(e),
                            ),
                            rule,
                        ),
                        self.reason_max_chars,
                    )
                )
        fail_count = sum(1 for r in results if r.audit_status == "FAIL")
        return ReviewReport(
            overall_status="FAIL" if fail_count else "PASS",
            results=results,
            summary={
                "total_rules": len(results),
                "passed": sum(1 for r in results if r.audit_status == "PASS"),
                "failed": fail_count,
            },
        )
