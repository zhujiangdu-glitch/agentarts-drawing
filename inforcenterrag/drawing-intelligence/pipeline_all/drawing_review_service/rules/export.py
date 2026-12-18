"""审核规则 Excel 导出。"""

from __future__ import annotations

import io
from typing import Any, Dict, List

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from drawing_review_service.models.schemas import RuleDefinition, RuleType
from drawing_review_service.report.export import severity_display

RULE_EXPORT_HEADERS = [
    "规则ID",
    "规则名称",
    "规则类型",
    "目标类别",
    "严重级别",
    "启用",
    "审核层级",
    "审核说明",
    "说明图数",
    "说明图描述",
    "正例数",
    "反例数",
    "正例说明",
    "反例说明",
    "创建时间",
]

RULE_TYPE_LABELS = {
    RuleType.TEXT_AREA.value: "文本",
    RuleType.KNOWN_ANNOTATION.value: "标注信息",
}


def _rule_few_shot_examples(rule: RuleDefinition) -> Dict[str, List[Any]]:
    raw = getattr(rule, "few_shot_examples", None)
    if isinstance(raw, dict):
        return raw
    if hasattr(rule, "to_dict"):
        few_shot = rule.to_dict().get("few_shot_examples")
        if isinstance(few_shot, dict):
            return few_shot
    return {"reference": [], "positive": [], "negative": []}


def rule_type_export_label(rule: RuleDefinition) -> str:
    from drawing_review_service.models.rule_model import RuleCategory, StructuredRule

    if isinstance(rule, StructuredRule) or getattr(rule, "rule_category", None) == RuleCategory.STRUCTURED:
        return "结构化"
    rule_type = getattr(rule, "rule_type", None)
    if rule_type is None and hasattr(rule, "to_dict"):
        raw = rule.to_dict().get("rule_type")
        if raw:
            return RULE_TYPE_LABELS.get(str(raw), str(raw))
        return "结构化"
    val = rule_type.value if isinstance(rule_type, RuleType) else str(rule_type or "")
    return RULE_TYPE_LABELS.get(val, val)


def _structured_natural_language(rule: RuleDefinition) -> str:
    """结构化规则审核说明：拼接 conditions[].natural_language。"""
    conds = getattr(rule, "conditions", None) or []
    parts: List[str] = []
    for c in conds:
        if not isinstance(c, dict):
            continue
        nl = str(c.get("natural_language") or "").strip()
        if nl:
            parts.append(nl)
    return "； ".join(parts)


def rule_audit_prompt_export(rule: RuleDefinition) -> str:
    prompt = str(getattr(rule, "audit_prompt", "") or "").strip()
    if prompt:
        return prompt
    if hasattr(rule, "to_dict"):
        data = rule.to_dict()
        prompt = str(data.get("audit_prompt") or data.get("modification_suggestion") or "").strip()
        if prompt:
            return prompt
    from drawing_review_service.models.rule_model import RuleCategory

    cat = getattr(rule, "rule_category", None)
    cat_v = cat.value if hasattr(cat, "value") else str(cat or "")
    if cat_v == RuleCategory.STRUCTURED.value or getattr(rule, "conditions", None):
        return _structured_natural_language(rule)
    return ""


def rule_target_label(rule: RuleDefinition, *, label_index: Dict[str, str] | None = None) -> str:
    from drawing_review_service.report.display_labels import result_target_display

    target = str(getattr(rule, "target_area_or_class", None) or "")
    rule_type = getattr(rule, "rule_type", None)
    if not target and hasattr(rule, "to_dict"):
        d = rule.to_dict()
        target = str(d.get("target_area_or_class") or d.get("review_area") or "")
        if not rule_type:
            rule_type = d.get("rule_type")
    rt = rule_type.value if isinstance(rule_type, RuleType) else str(rule_type or "")
    return result_target_display(target, rule_type=rt, label_index=label_index)


def _example_descriptions(examples: List[Any]) -> str:
    parts: List[str] = []
    for idx, item in enumerate(examples, start=1):
        if isinstance(item, dict):
            desc = str(item.get("description") or "").strip()
        else:
            desc = str(getattr(item, "description", "") or "").strip()
        if desc:
            parts.append(f"{idx}. {desc}")
    return "\n".join(parts)


def build_rules_export_rows(rules: List[RuleDefinition]) -> List[Dict[str, Any]]:
    from drawing_review_service.report.display_labels import build_audit_item_label_index

    label_index = build_audit_item_label_index()
    rows: List[Dict[str, Any]] = []
    for rule in sorted(rules, key=lambda r: (r.created_at or "", r.name or "", r.rule_id)):
        few_shot = _rule_few_shot_examples(rule)
        positive = few_shot.get("positive") or []
        negative = few_shot.get("negative") or []
        reference = few_shot.get("reference") or []
        rows.append(
            {
                "rule_id": rule.rule_id,
                "name": rule.name,
                "rule_type": rule_type_export_label(rule),
                "target": rule_target_label(rule, label_index=label_index),
                "severity": severity_display(rule.severity.value),
                "enabled": "是" if rule.enabled else "否",
                "text_audit_grain": getattr(rule, "text_audit_grain", None) or "area",
                "audit_prompt": rule_audit_prompt_export(rule),
                "reference_count": len(reference),
                "reference_descriptions": _example_descriptions(reference),
                "positive_count": len(positive),
                "negative_count": len(negative),
                "positive_descriptions": _example_descriptions(positive),
                "negative_descriptions": _example_descriptions(negative),
                "created_at": rule.created_at,
            }
        )
    return rows


def build_rules_xlsx(rules: List[RuleDefinition]) -> bytes:
    rows = build_rules_export_rows(rules)
    wb = Workbook()
    ws = wb.active
    ws.title = "审核规则"

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="1E3A5F")
    wrap = Alignment(wrap_text=True, vertical="top")

    ws.append(RULE_EXPORT_HEADERS)
    for col in range(1, len(RULE_EXPORT_HEADERS) + 1):
        cell = ws.cell(row=1, column=col)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = wrap

    for row in rows:
        ws.append(
            [
                row.get("rule_id", ""),
                row.get("name", ""),
                row.get("rule_type", ""),
                row.get("target", ""),
                row.get("severity", ""),
                row.get("enabled", ""),
                row.get("text_audit_grain", ""),
                row.get("audit_prompt", ""),
                row.get("reference_count", 0),
                row.get("reference_descriptions", ""),
                row.get("positive_count", 0),
                row.get("negative_count", 0),
                row.get("positive_descriptions", ""),
                row.get("negative_descriptions", ""),
                row.get("created_at", ""),
            ]
        )

    for r in range(2, ws.max_row + 1):
        for c in range(1, len(RULE_EXPORT_HEADERS) + 1):
            ws.cell(row=r, column=c).alignment = wrap

    widths = [14, 28, 12, 18, 14, 8, 8, 48, 8, 36, 8, 8, 36, 36, 22]
    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width

    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
