"""将确认的草稿规则发布到 RuleRegistry。"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from uuid import uuid4

from drawing_review_service.models.schemas import (
    FewShotExample,
    RULE_SOURCE_STANDARD_MANAGEMENT,
    RuleDefinition,
    RuleType,
    Severity,
)
from drawing_review_service.rules.registry import RuleRegistry
from standard_service.standards.models import DraftRule, StandardJob
from standard_service.standards.property_normalize import normalize_draft_property


def _parse_severity(raw: str) -> Severity:
    try:
        return Severity(str(raw or "WARNING").upper())
    except ValueError:
        return Severity.WARNING


def _normalize_grain(raw: str) -> str:
    grain = str(raw or "area").strip().lower()
    return grain if grain in ("area", "item") else "area"


def _copy_reference_refs(registry: RuleRegistry, rule_id: str, draft: DraftRule) -> List[FewShotExample]:
    """将草稿中的切片说明图复制为规则的 reference 说明图像。"""
    examples: List[FewShotExample] = []
    prov = draft.provenance or {}
    chapter = " / ".join(prov.get("title_path") or []) or prov.get("section_key") or ""
    clause = prov.get("clause_ref") or ""
    for idx, ref in enumerate(draft.positive_refs or []):
        src = Path(ref.path)
        if not src.is_file():
            continue
        ext = src.suffix or ".png"
        fname = f"ref_{idx + 1:02d}{ext}"
        content = src.read_bytes()
        dest = registry.store_example_image(rule_id, kind="reference", filename=fname, content=content)
        if chapter and clause and chapter != clause:
            desc = f"{chapter} / {clause}"
        else:
            desc = ref.description or clause or chapter or draft.name
        examples.append(FewShotExample(img_path=dest, description=str(desc)))
    return examples


def _enrich_draft_provenance(job: StandardJob, draft: DraftRule) -> Dict[str, Any]:
    """发布时补齐标准文件名等来源字段，供规则中心「标准管理」列展示。"""
    prov = dict(draft.provenance or {})
    if not prov.get("standard_id"):
        prov["standard_id"] = job.standard_id
    if not prov.get("standard_name"):
        prov["standard_name"] = job.name
    if not prov.get("source_filename"):
        prov["source_filename"] = job.source_filename
    return prov


def publish_draft_rules(
    job: StandardJob,
    draft_ids: List[str],
    registry: RuleRegistry,
    *,
    package_id: Optional[str] = None,
) -> Tuple[List[str], List[str]]:
    """发布选中的草稿为**自然语言**规则。返回 (published_rule_ids, errors)。

    - ``rule_source`` 固定为 ``standard_management``（规则中心可一键筛选「标准管理」）
    - ``package_id`` 默认 ``all_rules``；由发布时选择写入
    """
    id_set = set(draft_ids)
    published: List[str] = []
    errors: List[str] = []
    pkg = (package_id or "").strip() or "all_rules"

    for draft in job.draft_rules:
        if draft.draft_id not in id_set:
            continue
        if draft.mapping_status == "published":
            errors.append(f"{draft.draft_id}: 已发布")
            continue
        try:
            rt = RuleType(draft.rule_type)
        except ValueError:
            errors.append(f"{draft.draft_id}: 无效 rule_type {draft.rule_type}")
            continue

        rule_id = uuid4().hex[:12]
        reference = _copy_reference_refs(registry, rule_id, draft)
        grain = _normalize_grain(draft.text_audit_grain)
        prop = normalize_draft_property(
            draft.property or "",
            grain=grain,
            target=draft.target_area_or_class,
        )
        formats = [str(x).strip() for x in (draft.drawing_formats or []) if str(x).strip()]
        if not formats:
            formats = ["PDF"]
        rule = RuleDefinition(
            rule_id=rule_id,
            name=draft.name,
            rule_type=rt,
            target_area_or_class=draft.target_area_or_class,
            audit_prompt=draft.audit_prompt,
            enabled=True,
            severity=_parse_severity(draft.severity),
            package_ids=[pkg],
            rule_source=RULE_SOURCE_STANDARD_MANAGEMENT,
            text_audit_grain=grain,
            property=prop,
            drawing_formats=formats,
            modification_suggestion=str(draft.modification_suggestion or ""),
            few_shot_examples={"reference": reference, "positive": [], "negative": []},
            provenance=_enrich_draft_provenance(job, draft),
        )
        try:
            rule.validate()
            registry.save_rule(rule)
            draft.mapping_status = "published"
            draft.published_rule_id = rule_id
            published.append(rule_id)
        except Exception as e:
            errors.append(f"{draft.draft_id}: {e}")
            ex_dir = registry.examples_dir / rule_id
            if ex_dir.is_dir():
                shutil.rmtree(ex_dir, ignore_errors=True)

    return published, errors


def publish_draft_as_structured(
    job: StandardJob,
    draft_id: str,
    registry: RuleRegistry,
    *,
    package_id: Optional[str] = None,
    review_area: str,
    conditions: List[dict],
) -> Tuple[Optional[str], Optional[str]]:
    """将单条草稿发布为结构化规则。返回 (rule_id, error)。"""
    draft = next((d for d in job.draft_rules if d.draft_id == draft_id), None)
    if draft is None:
        return None, f"{draft_id}: 草稿不存在"
    if draft.mapping_status == "published":
        return None, f"{draft_id}: 已发布"
    conds = [dict(c) for c in (conditions or []) if isinstance(c, dict)]
    if not conds:
        return None, f"{draft_id}: 缺少结构化 conditions"
    area = str(review_area or "").strip()
    if not area:
        return None, f"{draft_id}: 缺少 review_area"
    pkg = (package_id or "").strip() or "all_rules"
    formats = [str(x).strip() for x in (draft.drawing_formats or []) if str(x).strip()]
    if not formats:
        formats = ["PDF"]
    # 确保 conditions 带上自然语言原文，便于 overlap / 展示
    prompt = str(draft.audit_prompt or "").strip()
    for c in conds:
        if prompt and not str(c.get("natural_language") or "").strip():
            c["natural_language"] = prompt
    try:
        rule = registry.create_structured_rule(
            name=draft.name,
            review_area=area,
            conditions=conds,
            severity=draft.severity or "WARNING",
            package_id=pkg,
            drawing_formats=formats,
            rule_source=RULE_SOURCE_STANDARD_MANAGEMENT,
            modification_suggestion=str(draft.modification_suggestion or ""),
            text_audit_grain="area",
        )
        reference = _copy_reference_refs(registry, rule.rule_id, draft)
        if reference:
            rule.few_shot_examples = {"reference": reference, "positive": [], "negative": []}
        rule.provenance = _enrich_draft_provenance(job, draft)
        registry.save_rule(rule)
        draft.mapping_status = "published"
        draft.published_rule_id = rule.rule_id
        return rule.rule_id, None
    except Exception as e:
        return None, f"{draft_id}: {e}"
