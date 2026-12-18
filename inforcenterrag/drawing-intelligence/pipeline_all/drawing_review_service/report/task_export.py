"""历史任务全面导出（解析 + 审核明细 + 规则详情）。"""

from __future__ import annotations

import io
import json
from typing import Any, Dict, List, Optional

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from drawing_review_service.models.annotation_targets import annotation_target_label
from drawing_review_service.models.schemas import (
    AnnotationRecord,
    ReviewJob,
    RuleDefinition,
    TEXT_AREA_LABELS,
)
from drawing_review_service.report.display_labels import ExportLabelContext, result_target_display
from drawing_review_service.report.export import build_audit_detail_rows, severity_display
from drawing_review_service.rules.export import RULE_TYPE_LABELS, rule_target_label
from drawing_review_service.rules.registry import RuleRegistry

TASK_OVERVIEW_HEADERS = [
    "任务名称",
    "批次ID",
    "源文件",
    "页码",
    "任务ID",
    "创建时间",
    "任务状态",
    "审核结论",
    "解析-文本",
    "解析-标注",
    "标注总数",
    "属性细类统计",
    "审核规则数",
    "通过规则数",
    "失败规则数",
]

TEXT_PARSE_HEADERS = [
    "任务名称",
    "源文件",
    "页码",
    "区域类型",
    "区域名称",
    "序号",
    "内容",
]

ANNOTATION_PARSE_HEADERS = [
    "任务名称",
    "源文件",
    "页码",
    "标注ID",
    "来源",
    "检测类",
    "属性细类",
    "区域",
    "内容",
    "VLM摘要",
    "置信度",
    "边界框",
]

AUDIT_DETAIL_HEADERS = [
    "任务名称",
    "源文件",
    "页码",
    "规则ID",
    "规则名称",
    "审核方式",
    "规则类型",
    "目标类别",
    "严重级别",
    "规则审核说明",
    "规则启用",
    "审核层级",
    "规则整体结果",
    "规则执行耗时(秒)",
    "标注ID",
    "字段/区域",
    "明细结果",
    "说明",
    "标注来源",
    "标注检测类",
    "标注属性",
    "标注内容",
    "标注VLM摘要",
]


def _audit_engine_label(engine: str) -> str:
    e = str(engine or "").strip().lower()
    if e == "code":
        return "代码审核"
    if e in ("model", "llm"):
        return "模型审核"
    return ""


def _job_task_name(job: ReviewJob) -> str:
    return job.task_name or job.display_name or job.source_filename or job.job_id


def _job_page_label(job: ReviewJob) -> str:
    if job.media_type == "pdf" and job.total_pages > 1:
        return f"{job.page_1based}/{job.total_pages}"
    return "1/1" if job.media_type == "pdf" else "-"


def _parse_track_label(job: ReviewJob) -> tuple[str, str]:
    ps = job.parse_status
    status_map = {"pending": "等待", "running": "进行中", "done": "完成", "failed": "失败", "skipped": "未启用"}

    def one(key: str) -> str:
        val = getattr(ps, key, "") if ps else ""
        return status_map.get(str(val), str(val or "-"))

    return one("text"), one("annotations")


def _format_text_item(item: Any) -> str:
    if item is None:
        return ""
    if isinstance(item, str):
        return item.strip()
    if isinstance(item, dict):
        parts = []
        for key, val in item.items():
            if val is None or val == "":
                continue
            parts.append(f"{key}: {val}")
        if parts:
            return "；".join(parts)
        return json.dumps(item, ensure_ascii=False)
    return json.dumps(item, ensure_ascii=False)


def _annotation_attr_label(ann: AnnotationRecord) -> str:
    if ann.attributes_zh:
        return ann.attributes_zh
    if ann.attribute_ids:
        return "、".join(annotation_target_label(aid) for aid in ann.attribute_ids)
    return ""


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


def _rule_audit_description(rule: RuleDefinition) -> str:
    prompt = str(getattr(rule, "audit_prompt", None) or "").strip()
    if prompt:
        return prompt
    cat = getattr(rule, "rule_category", None)
    cat_v = cat.value if hasattr(cat, "value") else str(cat or "")
    if cat_v == "structured" or getattr(rule, "conditions", None):
        return _structured_natural_language(rule)
    return ""


def _rule_type_label(rule: RuleDefinition, result: Dict[str, Any]) -> str:
    """与 report/export 一致：文本 / 标注信息（TEXT_AREA / KNOWN_ANNOTATION）。"""
    rt = getattr(rule, "rule_type", None)
    if rt is not None:
        val = rt.value if hasattr(rt, "value") else str(rt)
    elif hasattr(rule, "to_dict"):
        val = str(rule.to_dict().get("rule_type") or "")
    else:
        val = ""
    if not val:
        val = str(result.get("rule_type") or "")
    return RULE_TYPE_LABELS.get(val, val)


def _rule_info(registry: RuleRegistry, rule_id: str, result: Dict[str, Any]) -> Dict[str, Any]:
    rule: Optional[RuleDefinition] = registry.get_rule(rule_id)
    if rule:
        return {
            "rule_id": rule.rule_id,
            "rule_name": rule.name,
            "rule_type": _rule_type_label(rule, result),
            "target": rule_target_label(rule),
            "severity": severity_display(rule.severity.value),
            "audit_prompt": _rule_audit_description(rule),
            "enabled": "是" if rule.enabled else "否",
            "text_audit_grain": getattr(rule, "text_audit_grain", None) or "area",
        }
    target_id = str(result.get("target") or "")
    rule_type = str(result.get("rule_type") or "")
    return {
        "rule_id": rule_id,
        "rule_name": str(result.get("rule_name") or rule_id),
        "rule_type": RULE_TYPE_LABELS.get(rule_type, rule_type),
        "target": result_target_display(target_id, rule_type=rule_type),
        "severity": severity_display(str(result.get("severity") or "ERROR")),
        "audit_prompt": "（规则文件已删除或未找到）",
        "enabled": "-",
        "text_audit_grain": "-",
    }


def build_task_overview_rows(jobs: List[ReviewJob]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for job in jobs:
        text_status, ann_status = _parse_track_label(job)
        ann_total = len(job.drawing.annotations) if job.drawing else 0
        attr_parts: List[str] = []
        if job.drawing:
            counts: Dict[str, int] = {}
            for ann in job.drawing.annotations:
                for aid in ann.attribute_ids or []:
                    if aid == "unclassified":
                        continue
                    counts[aid] = counts.get(aid, 0) + 1
            attr_parts = [f"{annotation_target_label(k)}({v})" for k, v in sorted(counts.items())]

        report = job.report
        rows.append(
            {
                "task_name": _job_task_name(job),
                "batch_id": job.batch_id or "-",
                "source_filename": job.source_filename or "",
                "page": _job_page_label(job),
                "job_id": job.job_id,
                "created_at": job.created_at,
                "status": job.status.value if hasattr(job.status, "value") else str(job.status),
                "overall_status": report.overall_status if report else "-",
                "text_parse": text_status,
                "ann_parse": ann_status,
                "ann_total": ann_total,
                "attr_summary": "；".join(attr_parts) if attr_parts else "-",
                "rule_total": report.summary.get("total_rules", len(report.results)) if report else 0,
                "rule_passed": report.summary.get("passed", 0) if report else 0,
                "rule_failed": report.summary.get("failed", 0) if report else 0,
            }
        )
    return rows


def build_task_text_parse_rows(jobs: List[ReviewJob]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for job in jobs:
        if not job.drawing:
            continue
        ta = job.drawing.text_areas
        task_name = _job_task_name(job)
        filename = job.source_filename or ""
        page = _job_page_label(job)
        for area_key, label in TEXT_AREA_LABELS.items():
            items = ta.get_area(area_key)
            if area_key == "technical_requirements":
                item_list = list(items or [])
            else:
                item_list = list(items or [])
            if not item_list:
                rows.append(
                    {
                        "task_name": task_name,
                        "source_filename": filename,
                        "page": page,
                        "area_type": area_key,
                        "area_label": label,
                        "index": 0,
                        "content": "（无）",
                    }
                )
                continue
            for idx, item in enumerate(item_list, start=1):
                rows.append(
                    {
                        "task_name": task_name,
                        "source_filename": filename,
                        "page": page,
                        "area_type": area_key,
                        "area_label": label,
                        "index": idx,
                        "content": _format_text_item(item),
                    }
                )
    return rows


def build_task_annotation_rows(jobs: List[ReviewJob]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for job in jobs:
        if not job.drawing:
            continue
        task_name = _job_task_name(job)
        filename = job.source_filename or ""
        page = _job_page_label(job)
        for ann in job.drawing.annotations:
            rows.append(
                {
                    "task_name": task_name,
                    "source_filename": filename,
                    "page": page,
                    "annotation_id": ann.annotation_id,
                    "source": ann.source,
                    "class_name": ann.class_name,
                    "attributes": _annotation_attr_label(ann),
                    "region": ann.region,
                    "content": ann.content,
                    "vlm_summary": ann.vlm_summary,
                    "confidence": ann.confidence,
                    "bbox": json.dumps(ann.bbox, ensure_ascii=False) if ann.bbox else "",
                }
            )
    return rows


def build_task_audit_detail_rows(
    jobs: List[ReviewJob],
    registry: RuleRegistry,
    *,
    label_ctx: ExportLabelContext | None = None,
) -> List[Dict[str, Any]]:
    ctx = label_ctx or ExportLabelContext(registry)
    rows: List[Dict[str, Any]] = []
    for job in jobs:
        if not job.report:
            continue
        task_name = _job_task_name(job)
        filename = job.source_filename or ""
        page = _job_page_label(job)
        ann_map: Dict[str, AnnotationRecord] = {}
        if job.drawing:
            ann_map = {a.annotation_id: a for a in job.drawing.annotations if a.annotation_id}

        for result in job.report.results:
            rd = result.to_dict() if hasattr(result, "to_dict") else dict(result)
            rule_meta = _rule_info(registry, str(rd.get("rule_id") or ""), rd)
            rule_status = str(rd.get("audit_status") or "")
            elapsed = rd.get("elapsed_sec", "")
            detail_rows = build_audit_detail_rows(rd)
            if not detail_rows:
                detail_rows = [
                    {
                        "annotation_id": "",
                        "field_name": "",
                        "item_status": rule_status,
                        "reason": str(rd.get("audit_summary") or "（无明细）"),
                    }
                ]

            for detail in detail_rows:
                ann_id = detail.get("annotation_id", "")
                ann = ann_map.get(ann_id) if ann_id else None
                rows.append(
                    {
                        "task_name": task_name,
                        "source_filename": filename,
                        "page": page,
                        "rule_id": rule_meta["rule_id"],
                        "rule_name": rule_meta["rule_name"],
                        "audit_engine": _audit_engine_label(
                            str(rd.get("audit_engine") or rd.get("engine") or "")
                        ),
                        "rule_type": rule_meta["rule_type"],
                        "target": rule_meta["target"],
                        "severity": rule_meta["severity"],
                        "audit_prompt": rule_meta["audit_prompt"],
                        "enabled": rule_meta["enabled"],
                        "text_audit_grain": rule_meta["text_audit_grain"],
                        "rule_status": ctx.audit_status(rule_status),
                        "elapsed_sec": elapsed,
                        "annotation_id": ann_id,
                        "field_name": ctx.field_name(detail.get("field_name", "")),
                        "item_status": ctx.audit_status(detail.get("item_status", "")),
                        "reason": detail.get("reason", ""),
                        "ann_source": ann.source if ann else "",
                        "ann_class": ann.class_name if ann else "",
                        "ann_attributes": _annotation_attr_label(ann) if ann else "",
                        "ann_content": ann.content if ann else "",
                        "ann_vlm_summary": ann.vlm_summary if ann else "",
                    }
                )
    return rows


def _style_sheet(ws: Worksheet, headers: List[str], rows: List[List[Any]], widths: List[int]) -> None:
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="1E3A5F")
    wrap = Alignment(wrap_text=True, vertical="top")

    ws.append(headers)
    for col in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = wrap

    for row in rows:
        ws.append(row)

    for r in range(2, ws.max_row + 1):
        for c in range(1, len(headers) + 1):
            ws.cell(row=r, column=c).alignment = wrap

    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width

    ws.freeze_panes = "A2"


def build_task_export_xlsx(jobs: List[ReviewJob], registry: RuleRegistry) -> bytes:
    overview = build_task_overview_rows(jobs)
    text_rows = build_task_text_parse_rows(jobs)
    ann_rows = build_task_annotation_rows(jobs)
    audit_rows = build_task_audit_detail_rows(jobs, registry)

    wb = Workbook()
    ws0 = wb.active
    ws0.title = "任务概览"
    _style_sheet(
        ws0,
        TASK_OVERVIEW_HEADERS,
        [
            [
                r["task_name"],
                r["batch_id"],
                r["source_filename"],
                r["page"],
                r["job_id"],
                r["created_at"],
                r["status"],
                r["overall_status"],
                r["text_parse"],
                r["ann_parse"],
                r["ann_total"],
                r["attr_summary"],
                r["rule_total"],
                r["rule_passed"],
                r["rule_failed"],
            ]
            for r in overview
        ],
        [22, 14, 28, 8, 34, 22, 12, 10, 10, 10, 10, 36, 10, 10, 10],
    )

    ws1 = wb.create_sheet("解析-文本")
    _style_sheet(
        ws1,
        TEXT_PARSE_HEADERS,
        [
            [
                r["task_name"],
                r["source_filename"],
                r["page"],
                r["area_type"],
                r["area_label"],
                r["index"],
                r["content"],
            ]
            for r in text_rows
        ],
        [22, 28, 8, 16, 14, 8, 60],
    )

    ws2 = wb.create_sheet("解析-标注")
    _style_sheet(
        ws2,
        ANNOTATION_PARSE_HEADERS,
        [
            [
                r["task_name"],
                r["source_filename"],
                r["page"],
                r["annotation_id"],
                r["source"],
                r["class_name"],
                r["attributes"],
                r["region"],
                r["content"],
                r["vlm_summary"],
                r["confidence"],
                r["bbox"],
            ]
            for r in ann_rows
        ],
        [22, 28, 8, 12, 8, 14, 20, 12, 24, 36, 10, 24],
    )

    ws3 = wb.create_sheet("审核明细")
    _style_sheet(
        ws3,
        AUDIT_DETAIL_HEADERS,
        [
            [
                r["task_name"],
                r["source_filename"],
                r["page"],
                r["rule_id"],
                r["rule_name"],
                r["audit_engine"],
                r["rule_type"],
                r["target"],
                r["severity"],
                r["audit_prompt"],
                r["enabled"],
                r["text_audit_grain"],
                r["rule_status"],
                r["elapsed_sec"],
                r["annotation_id"],
                r["field_name"],
                r["item_status"],
                r["reason"],
                r["ann_source"],
                r["ann_class"],
                r["ann_attributes"],
                r["ann_content"],
                r["ann_vlm_summary"],
            ]
            for r in audit_rows
        ],
        [22, 28, 8, 14, 26, 12, 12, 16, 14, 48, 8, 8, 10, 12, 12, 14, 10, 48, 8, 14, 20, 24, 36],
    )

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def task_export_filename(jobs: List[ReviewJob]) -> str:
    if not jobs:
        return "任务导出.xlsx"
    j0 = jobs[0]
    base = (j0.task_name or j0.source_filename or j0.job_id[:8]).rsplit(".", 1)[0]
    if len(jobs) > 1:
        return f"{base}_任务导出_{len(jobs)}文件.xlsx"
    return f"{base}_任务导出.xlsx"
