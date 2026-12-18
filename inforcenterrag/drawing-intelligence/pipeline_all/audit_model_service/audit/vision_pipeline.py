"""VLM 已知类别标注审核管道（单条审核 + 多线程并行）。

子类型过滤：规则带 annotation_type 时，不匹配的切片记条目级 SKIP（不送 VLM）。
本图无该类别标注：直接规则级 SKIP（代码判定，不调 VLM）。
规则级：有 FAIL→FAIL；有实际送审 PASS→PASS；全未送审→SKIP。
"""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from audit_engine_service.adapters.resolve_annotation_context import (
    classify_annotation_for_subtype_rule,
)
from audit_model_service.audit.clients import VlmClient, normalize_audit_result
from audit_model_service.audit.example_merge import ExampleMergeConfig, build_few_shot_pairs
from drawing_review_service.models.annotation_targets import annotation_target_label
from drawing_review_service.models.schemas import (
    AnnotationRecord,
    AuditIssue,
    AuditResult,
    RuleDefinition,
    UnifiedDrawingModel,
)

VISION_AUDIT_SYSTEM = """你是工程图纸标注视觉审核专家。
你将看到若干「示例图」（标准说明 / 正例拼图 / 反例拼图）以及一张「待审切图」。标准说明图来自标准原文切片，仅作条文背景参考；正例/反例可能以拼图形式呈现，子图标注为「真值1」「真值2」或「反例1」「反例2」等。核心审核原则是用户的【审核需求】。
你必须严格输出一个 JSON 对象：

{
  "audit_status": "PASS 或 FAIL",
  "item_results": [
    {
      "annotation_id": "待审标注 ID",
      "status": "PASS 或 FAIL",
      "reason": "仅针对该标注的结论说明（一句话，不超过 150 字，禁止引用或对比其它标注）"
    }
  ],
  "issue_list": [
    {
      "annotation_id": "待审标注 ID",
      "crop_path": "切图路径（如有）",
      "reason": "具体问题描述"
    }
  ],
  "audit_summary": "可选，总体概括"
}

规则：
- 仅审核【待审切图】，不要对示例图输出结果
- item_results 必须仅包含本条待审标注，且 annotation_id 与清单一致
- reason 只描述该 annotation_id，禁止对比或引用其它标注；audit_summary 与 reason 各不超过 150 字
- status 为 FAIL 的标注须同步写入 issue_list（reason 与 item_results 中一致）
- 若所有待审标注均符合要求，audit_status 为 PASS，issue_list 为空数组
- 否则 audit_status 为 FAIL
- 若用户消息含【子类型约束】，仅按该子类型相关要求判断；不要因其它子类型特征判定 FAIL
"""


@dataclass
class _SingleAuditOutcome:
    index: int
    annotation_id: str
    raw_part: Dict
    item_results: List[Dict[str, str]]
    issues_raw: List[Dict[str, str]]
    batch_summary: str
    status: str
    any_fail: bool
    pass_lines: List[str]


def _rule_annotation_type(rule: RuleDefinition) -> Optional[Dict[str, Any]]:
    raw = getattr(rule, "annotation_type", None)
    if isinstance(raw, dict) and str(raw.get("value") or "").strip():
        return {
            "id": str(raw.get("id") or ""),
            "label_zh": str(raw.get("label_zh") or ""),
            "value": str(raw.get("value") or "").strip(),
            "parentField": str(raw.get("parentField") or ""),
        }
    return None


def _subtype_constraint_block(annotation_type: Optional[Dict[str, Any]]) -> str:
    if not annotation_type:
        return ""
    label = str(annotation_type.get("label_zh") or annotation_type.get("value") or "").strip()
    value = str(annotation_type.get("value") or "").strip()
    if not label and not value:
        return ""
    shown = label if label else value
    extra = f"（枚举值 {value}）" if value and label and value != label else ""
    return (
        f"【子类型约束】本规则仅审核「{shown}」{extra}。"
        f"系统已筛选待审切图；请只依据该子类型相关要求给出 PASS/FAIL。\n\n"
    )


def _build_few_shot(
    rule: RuleDefinition,
    *,
    merge_cfg: ExampleMergeConfig | None = None,
    merge_cache_root: Path | None = None,
    rules_dir: Path | None = None,
    data_dir: Path | None = None,
    pipeline_root: Path | None = None,
) -> List[Tuple[str, str]]:
    cfg = merge_cfg or ExampleMergeConfig()
    return build_few_shot_pairs(
        rule.rule_id,
        rule.few_shot_examples or {},
        cache_root=merge_cache_root,
        cfg=cfg,
        rules_dir=rules_dir,
        data_dir=data_dir,
        pipeline_root=pipeline_root,
    )


def _build_single_audit_payload(
    ann: AnnotationRecord,
    *,
    cls: str,
    cls_label: str,
    audit_prompt: str,
    annotation_type: Optional[Dict[str, Any]] = None,
) -> tuple[str, List[str]]:
    attrs_note = f", attributes={ann.attributes_zh!r}" if ann.attributes_zh else ""
    src_note = ann.source if getattr(ann, "source", "YOLO") else "YOLO"
    id_line = (
        f"- annotation_id={ann.annotation_id}, source={src_note}, class={ann.class_name or '—'}{attrs_note}, "
        f"content={ann.content!r}, crop_path={ann.crop_path}"
    )
    crop_paths: List[str] = []
    if ann.crop_path and Path(ann.crop_path).is_file():
        crop_paths.append(ann.crop_path)
    user_text = (
        f"【目标类别】{cls_label} ({cls})\n\n"
        f"{_subtype_constraint_block(annotation_type)}"
        f"【用户审核需求】\n{audit_prompt}\n\n"
        f"【兜底原则】正例/反例仅供参考；核心原则是上述审核需求。\n\n"
        f"【待审标注】（单条审核，item_results 仅含 1 条）\n"
        f"{id_line}"
    )
    return user_text, crop_paths


def _skip_outcome(
    ann: AnnotationRecord,
    *,
    index: int,
    reason: str,
) -> _SingleAuditOutcome:
    msg = reason or "标注类型不匹配，跳过审核"
    return _SingleAuditOutcome(
        index=index,
        annotation_id=ann.annotation_id,
        raw_part={
            "annotation_id": ann.annotation_id,
            "index": index + 1,
            "skipped": True,
            "reason": msg,
        },
        item_results=[
            {
                "annotation_id": ann.annotation_id,
                "field_name": "",
                "item_status": "SKIP",
                "status": "SKIP",
                "reason": msg,
            }
        ],
        issues_raw=[],
        batch_summary="",
        status="SKIP",
        any_fail=False,
        pass_lines=[],
    )


def _audit_single_annotation(
    ann: AnnotationRecord,
    *,
    index: int,
    cls: str,
    cls_label: str,
    audit_prompt: str,
    few_shot: List[Tuple[str, str]],
    vlm: VlmClient,
    annotation_type: Optional[Dict[str, Any]] = None,
) -> _SingleAuditOutcome:
    user_text, crop_paths = _build_single_audit_payload(
        ann,
        cls=cls,
        cls_label=cls_label,
        audit_prompt=audit_prompt,
        annotation_type=annotation_type,
    )
    try:
        raw_obj = vlm.audit_batch(VISION_AUDIT_SYSTEM, user_text, crop_paths, few_shot=few_shot)
    except Exception as e:
        err = str(e)
        fail_reason = f"审核调用失败: {err}"
        return _SingleAuditOutcome(
            index=index,
            annotation_id=ann.annotation_id,
            raw_part={"annotation_id": ann.annotation_id, "index": index + 1, "error": err},
            item_results=[
                {
                    "annotation_id": ann.annotation_id,
                    "field_name": "",
                    "item_status": "FAIL",
                    "reason": fail_reason,
                }
            ],
            issues_raw=[{"annotation_id": ann.annotation_id, "reason": fail_reason}],
            batch_summary="",
            status="FAIL",
            any_fail=True,
            pass_lines=[],
        )
    status, issues_raw, batch_summary, item_results = normalize_audit_result(raw_obj)

    any_fail = False
    pass_lines: List[str] = []
    if item_results:
        if any(item.get("item_status") == "FAIL" for item in item_results):
            any_fail = True
        elif status == "FAIL":
            any_fail = True
        else:
            pass_lines.extend(
                f"{item['annotation_id']}: {item['reason']}"
                for item in item_results
                if item.get("reason")
            )
    else:
        if status == "FAIL":
            any_fail = True
        elif batch_summary:
            pass_lines.append(batch_summary)

    return _SingleAuditOutcome(
        index=index,
        annotation_id=ann.annotation_id,
        raw_part={"annotation_id": ann.annotation_id, "index": index + 1, "result": raw_obj},
        item_results=item_results,
        issues_raw=issues_raw,
        batch_summary=batch_summary,
        status=status,
        any_fail=any_fail,
        pass_lines=pass_lines,
    )


def _merge_single_outcomes(outcomes: List[_SingleAuditOutcome]) -> tuple[
    List[Dict[str, str]],
    List[AuditIssue],
    List[str],
    bool,
    List[Dict],
    int,
]:
    all_item_details: List[Dict[str, str]] = []
    all_issues: List[AuditIssue] = []
    pass_summaries: List[str] = []
    raw_parts: List[Dict] = []
    any_fail = False
    skip_count = 0

    for outcome in outcomes:
        raw_parts.append(outcome.raw_part)
        if outcome.status == "SKIP":
            skip_count += 1
        if outcome.any_fail:
            any_fail = True
        pass_summaries.extend(outcome.pass_lines)
        all_item_details.extend(outcome.item_results)
        for item in outcome.issues_raw:
            all_issues.append(
                AuditIssue(
                    annotation_id=item.get("annotation_id", ""),
                    crop_path=item.get("crop_path", ""),
                    reason=item.get("reason", ""),
                )
            )

    if all_item_details:
        dedup_items: Dict[str, Dict[str, str]] = {}
        for item in all_item_details:
            key = item.get("annotation_id") or item.get("reason", "")
            if key:
                dedup_items[key] = item
        all_item_details = list(dedup_items.values())
        all_issues = [
            AuditIssue(
                annotation_id=item["annotation_id"],
                reason=item["reason"],
            )
            for item in all_item_details
            if item.get("item_status") == "FAIL"
        ]
        skip_count = sum(1 for item in all_item_details if item.get("item_status") == "SKIP")
    else:
        dedup: Dict[str, AuditIssue] = {}
        for issue in all_issues:
            key = issue.annotation_id or issue.reason
            dedup[key] = issue
        all_issues = list(dedup.values())

    return all_item_details, all_issues, pass_summaries, any_fail, raw_parts, skip_count


def _build_audit_summary(
    *,
    any_fail: bool,
    pass_summaries: List[str],
    item_details: List[Dict[str, str]],
    skip_count: int,
    audited_count: int,
) -> str:
    skip_note = f"跳过 {skip_count} 项不适用标注" if skip_count else ""
    if any_fail:
        return skip_note
    if pass_summaries:
        body = "；".join(pass_summaries)
        return f"{body}；{skip_note}" if skip_note else body
    if audited_count == 0 and skip_count:
        return f"模型审核无适用对象（{skip_note}）"
    if skip_note and not item_details:
        return skip_note
    if skip_note:
        return skip_note
    return ""


def run_vision_audit(
    rule: RuleDefinition,
    drawing: UnifiedDrawingModel,
    vlm: VlmClient,
    *,
    max_workers: int = 4,
    merge_cfg: ExampleMergeConfig | None = None,
    merge_cache_root: Path | None = None,
    rules_dir: Path | None = None,
    data_dir: Path | None = None,
    pipeline_root: Path | None = None,
) -> AuditResult:
    """对命中规则的标注逐条审核；多条标注时通过线程池并行调用 VLM。"""
    t0 = time.perf_counter()
    cls = rule.target_area_or_class
    cls_label = annotation_target_label(cls)
    targets = drawing.annotations_for_target(cls)
    annotation_type = _rule_annotation_type(rule)

    if not targets:
        # 无命中标注：未送审，代码直接 SKIP（不调 VLM）；勿标 PASS 以免虚增正确率
        return AuditResult(
            rule_id=rule.rule_id,
            rule_name=rule.name,
            rule_type=rule.rule_type.value,
            target=cls,
            severity=rule.severity.value if hasattr(rule.severity, "value") else str(rule.severity),
            audit_status="SKIP",
            issue_list=[],
            item_details=[],
            audit_summary="本图无该类别标注，跳过审核",
            raw_response=json.dumps({"note": "无该类别标注"}, ensure_ascii=False),
            elapsed_sec=time.perf_counter() - t0,
            batch_count=0,
            audit_engine="model",
        )

    to_audit: List[Tuple[int, AnnotationRecord]] = []
    outcomes: List[_SingleAuditOutcome] = []
    for i, ann in enumerate(targets):
        decision = classify_annotation_for_subtype_rule(
            ann,
            dimension_type_id=cls,
            annotation_type=annotation_type,
        )
        action = decision.get("action")
        if action == "skip":
            outcomes.append(
                _skip_outcome(ann, index=i, reason=str(decision.get("reason") or ""))
            )
        else:
            to_audit.append((i, ann))

    few_shot = _build_few_shot(
        rule,
        merge_cfg=merge_cfg,
        merge_cache_root=merge_cache_root,
        rules_dir=rules_dir,
        data_dir=data_dir,
        pipeline_root=pipeline_root,
    )
    audit_prompt = rule.effective_audit_prompt()
    workers = min(max(int(max_workers), 1), max(len(to_audit), 1))

    if to_audit:
        if workers <= 1 or len(to_audit) <= 1:
            for i, ann in to_audit:
                outcomes.append(
                    _audit_single_annotation(
                        ann,
                        index=i,
                        cls=cls,
                        cls_label=cls_label,
                        audit_prompt=audit_prompt,
                        few_shot=few_shot,
                        vlm=vlm,
                        annotation_type=annotation_type,
                    )
                )
        else:
            ordered_map: Dict[int, _SingleAuditOutcome] = {}
            with ThreadPoolExecutor(max_workers=workers) as ex:
                futs = {
                    ex.submit(
                        _audit_single_annotation,
                        ann,
                        index=i,
                        cls=cls,
                        cls_label=cls_label,
                        audit_prompt=audit_prompt,
                        few_shot=few_shot,
                        vlm=vlm,
                        annotation_type=annotation_type,
                    ): i
                    for i, ann in to_audit
                }
                for fut in as_completed(futs):
                    ordered_map[futs[fut]] = fut.result()
            outcomes.extend(ordered_map[i] for i, _ in to_audit if i in ordered_map)

    outcomes.sort(key=lambda o: o.index)

    all_item_details, all_issues, pass_summaries, any_fail, raw_parts, skip_count = (
        _merge_single_outcomes(outcomes)
    )
    audited_count = sum(1 for o in outcomes if o.status != "SKIP")
    summary = _build_audit_summary(
        any_fail=any_fail,
        pass_summaries=pass_summaries,
        item_details=all_item_details,
        skip_count=skip_count,
        audited_count=audited_count,
    )

    # 规则级结论与条目对齐：有 FAIL→FAIL；否则有实际审核 PASS→PASS；全 SKIP→SKIP
    if any_fail:
        rule_status = "FAIL"
    elif audited_count > 0:
        rule_status = "PASS"
    elif skip_count > 0:
        rule_status = "SKIP"
    else:
        rule_status = "PASS"

    return AuditResult(
        rule_id=rule.rule_id,
        rule_name=rule.name,
        rule_type=rule.rule_type.value,
        target=cls,
        severity=rule.severity.value if hasattr(rule.severity, "value") else str(rule.severity),
        audit_status=rule_status,
        issue_list=all_issues,
        item_details=all_item_details,
        audit_summary=summary,
        raw_response=json.dumps(raw_parts, ensure_ascii=False),
        elapsed_sec=time.perf_counter() - t0,
        batch_count=len(outcomes),
        audit_engine="model",
    )
