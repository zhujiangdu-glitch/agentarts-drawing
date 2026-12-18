"""审核报告明细行构建与 Excel 导出。"""

from __future__ import annotations

import io
import json
import re
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import quote

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from drawing_review_service.models.schemas import ReviewJob
from drawing_review_service.report.display_labels import ExportLabelContext

_ANN_ID_RE = re.compile(r"\b(ann_\d+)\b")

EXPORT_HEADERS = [
    "任务名称",
    "源文件",
    "规则名称",
    "规则类型",
    "严重级别",
    "审核目标",
    "规则结果",
    "标注 ID",
    "字段/区域",
    "明细结果",
    "说明",
]

SEVERITY_LABELS = {
    "ERROR": "错误",
    "WARNING": "警告",
    "INFO": "提示",
}


def severity_display(severity: str) -> str:
    key = (severity or "ERROR").upper()
    label = SEVERITY_LABELS.get(key, key)
    return f"{label} ({key})" if label != key else key


def attachment_content_disposition(filename: str) -> str:
    """生成含中文文件名的 Content-Disposition（HTTP 头须 latin-1，须 RFC 5987 编码）。"""
    ascii_fallback = "".join(
        c if 32 <= ord(c) < 127 and c not in ('"', "\\") else "_"
        for c in filename
    ).strip("._") or "audit_report.xlsx"
    if not ascii_fallback.lower().endswith(".xlsx"):
        ascii_fallback = f"{ascii_fallback}.xlsx"
    encoded = quote(filename, safe="")
    return f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{encoded}"


_FILENAME_ILLEGAL_RE = re.compile(r'[\\/:*?"<>|\r\n]+')


def _safe_filename_part(text: str, *, fallback: str = "未命名") -> str:
    s = _FILENAME_ILLEGAL_RE.sub("_", str(text or "").strip())
    s = re.sub(r"_+", "_", s).strip("._ ")
    return s or fallback


def _package_names_for_job(job: ReviewJob, package_store: Any = None) -> List[str]:
    pkg_ids = [str(x).strip() for x in (job.package_ids or []) if str(x).strip()]
    if not pkg_ids and job.report:
        seen: set[str] = set()
        for result in job.report.results:
            rd = result.to_dict() if hasattr(result, "to_dict") else dict(result)
            pid = str(rd.get("package_id") or "").strip()
            if pid and pid not in seen:
                seen.add(pid)
                pkg_ids.append(pid)
    if not package_store:
        return pkg_ids
    names: List[str] = []
    for pkg_id in pkg_ids:
        pkg = package_store.get_package(pkg_id)
        label = (pkg or {}).get("name") or pkg_id
        names.append(_safe_filename_part(str(label), fallback=pkg_id))
    return names


def _job_source_filename(job: ReviewJob) -> str:
    return str(job.source_filename or Path(job.image_path).name or job.job_id).strip()


def report_export_filename(
    job: ReviewJob,
    package_store: Any = None,
    *,
    export_date: str | None = None,
) -> str:
    """审核报告 Excel 默认文件名：任务名_图纸名_规则包1-规则包2_日期.xlsx"""
    from datetime import datetime

    drawing_name = _safe_filename_part(_job_source_filename(job), fallback=job.job_id[:8])
    task_part = _safe_filename_part((job.task_name or "").strip() or _job_source_filename(job))
    drawing_part = drawing_name
    pkg_names = _package_names_for_job(job, package_store)
    pkg_part = _safe_filename_part("-".join(pkg_names), fallback="全部规则") if pkg_names else "全部规则"
    date_part = export_date or datetime.now().strftime("%Y%m%d")
    return f"{task_part}_{drawing_part}_{pkg_part}_{date_part}.xlsx"


def _extract_pass_summary_from_raw(raw: str) -> str:
    if not raw:
        return ""
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError:
        return raw.strip()
    if isinstance(obj, str):
        return obj
    if isinstance(obj, dict):
        for key in ("audit_summary", "summary", "note"):
            if obj.get(key):
                return str(obj[key])
    if isinstance(obj, list):
        parts = []
        for item in obj:
            if not isinstance(item, dict):
                continue
            res = item.get("result") if isinstance(item.get("result"), dict) else item
            if isinstance(res, dict):
                for key in ("audit_summary", "summary"):
                    if res.get(key):
                        parts.append(str(res[key]))
        return "；".join(parts)
    return ""


def parse_pass_summary_rows(summary: str, *, item_status: str = "PASS") -> List[Dict[str, str]]:
    text = (summary or "").strip()
    if not text:
        return []
    if not _ANN_ID_RE.search(text):
        return [{"annotation_id": "", "field_name": "", "item_status": item_status, "reason": text}]

    parts = _ANN_ID_RE.split(text)
    ids = _ANN_ID_RE.findall(text)
    rows: List[Dict[str, str]] = []
    intro = (parts[0] or "").strip()
    for idx, ann_id in enumerate(ids):
        tail = (parts[idx * 2 + 2] or "").strip().lstrip("，,：:；; ")
        reason = tail or text
        if idx == 0 and intro:
            reason = f"{intro} {reason}".strip()
        rows.append(
            {
                "annotation_id": ann_id,
                "field_name": "",
                "item_status": item_status,
                "reason": reason,
            }
        )
    return rows


def build_audit_detail_rows(result: Dict[str, Any]) -> List[Dict[str, str]]:
    """将单条规则审核结果拆分为明细行。

    - 有 item_details：按条目（标注实例 / 文本 item 轮询）
    - 文本 area 整区（无 item_details）：固定一行整区，issue_list 并入 reason
    """
    item_details = result.get("item_details") or []
    if item_details:
        rows: List[Dict[str, str]] = []
        for item in item_details:
            if not isinstance(item, dict):
                continue
            rows.append(
                {
                    "annotation_id": str(item.get("annotation_id") or ""),
                    "field_name": str(item.get("field_name") or ""),
                    "item_status": str(item.get("item_status") or item.get("status") or ""),
                    "reason": str(item.get("reason") or item.get("message") or ""),
                }
            )
        if rows:
            return rows

    status = str(result.get("audit_status") or "")
    rule_type = str(result.get("rule_type") or "")
    is_text = "TEXT" in rule_type.upper()
    issues = [x for x in (result.get("issue_list") or []) if isinstance(x, dict)]

    if is_text:
        summary = str(result.get("audit_summary") or "").strip()
        if not summary:
            summary = _extract_pass_summary_from_raw(str(result.get("raw_response") or ""))
        bits: List[str] = []
        for issue in issues:
            fname = str(issue.get("field_name") or "").strip()
            reason = str(issue.get("reason") or "").strip()
            if fname and reason:
                bits.append(f"{fname}: {reason}")
            elif reason:
                bits.append(reason)
            elif fname:
                bits.append(fname)
        if bits:
            joined = "；".join(bits[:12])
            if len(bits) > 12:
                joined += f" …另有 {len(bits) - 12} 条"
            summary = f"{summary}｜问题：{joined}".strip("｜") if summary else f"问题：{joined}"
        return [
            {
                "annotation_id": "",
                "field_name": "",
                "item_status": status or ("FAIL" if bits else "PASS"),
                "reason": summary or "（无详细说明）",
            }
        ]

    rows = []
    for issue in issues:
        rows.append(
            {
                "annotation_id": str(issue.get("annotation_id") or ""),
                "field_name": str(issue.get("field_name") or ""),
                "item_status": "FAIL",
                "reason": str(issue.get("reason") or ""),
            }
        )

    if rows:
        return rows

    summary = str(result.get("audit_summary") or "").strip()
    if not summary:
        summary = _extract_pass_summary_from_raw(str(result.get("raw_response") or ""))

    if summary:
        parsed = parse_pass_summary_rows(summary, item_status=status or "PASS")
        if parsed:
            return parsed

    if status:
        return [
            {
                "annotation_id": "",
                "field_name": "",
                "item_status": status,
                "reason": summary or "（无详细说明）",
            }
        ]
    return []


def build_report_export_rows(
    job: ReviewJob,
    *,
    label_ctx: ExportLabelContext | None = None,
) -> List[Dict[str, str]]:
    if not job.report:
        return []

    ctx = label_ctx or ExportLabelContext()
    task_name = job.task_name or job.display_name or job.source_filename
    filename = job.source_filename or ""
    export_rows: List[Dict[str, str]] = []

    for result in job.report.results:
        rd = result.to_dict() if hasattr(result, "to_dict") else dict(result)
        rule_name = str(rd.get("rule_name") or rd.get("rule_id") or "")
        severity = str(rd.get("severity") or "ERROR")
        rule_status = str(rd.get("audit_status") or "")

        detail_rows = build_audit_detail_rows(rd)
        if not detail_rows:
            detail_rows = [
                {
                    "annotation_id": "",
                    "field_name": "",
                    "item_status": rule_status,
                    "reason": "（无明细）",
                }
            ]

        for detail in detail_rows:
            export_rows.append(
                {
                    "task_name": task_name,
                    "source_filename": filename,
                    "rule_name": rule_name,
                    "rule_type": ctx.rule_type(str(rd.get("rule_type") or "")),
                    "severity": severity_display(severity),
                    "target": ctx.target(rd),
                    "rule_status": ctx.audit_status(rule_status),
                    "annotation_id": detail.get("annotation_id", ""),
                    "field_name": ctx.field_name(detail.get("field_name", "")),
                    "item_status": ctx.audit_status(detail.get("item_status", "")),
                    "reason": detail.get("reason", ""),
                }
            )

    return export_rows


def build_report_xlsx(
    job: ReviewJob,
    *,
    label_ctx: ExportLabelContext | None = None,
) -> bytes:
    rows = build_report_export_rows(job, label_ctx=label_ctx)
    wb = Workbook()
    ws = wb.active
    ws.title = "审核报告"

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="1E3A5F")
    wrap = Alignment(wrap_text=True, vertical="top")

    ws.append(EXPORT_HEADERS)
    for col in range(1, len(EXPORT_HEADERS) + 1):
        cell = ws.cell(row=1, column=col)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = wrap

    for row in rows:
        ws.append(
            [
                row.get("task_name", ""),
                row.get("source_filename", ""),
                row.get("rule_name", ""),
                row.get("rule_type", ""),
                row.get("severity", ""),
                row.get("target", ""),
                row.get("rule_status", ""),
                row.get("annotation_id", ""),
                row.get("field_name", ""),
                row.get("item_status", ""),
                row.get("reason", ""),
            ]
        )

    for r in range(2, ws.max_row + 1):
        for c in range(1, len(EXPORT_HEADERS) + 1):
            ws.cell(row=r, column=c).alignment = wrap

    widths = [22, 28, 26, 14, 12, 14, 10, 12, 14, 10, 60]
    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width

    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
