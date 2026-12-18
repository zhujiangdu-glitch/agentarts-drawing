"""LLM 文本区域审核管道。

- 标题栏 / 技术要求：默认整区一次送审（area）
- 明细栏 / 变更栏 / 标题栏：grain=item 时按条目轮询（明细/变更=行，标题栏=字段行）
- 空值（null/空串/破折号等）一律视为不符合格式/必填类要求 → FAIL
- grain=item 且目标块结构化为空 → 代码直接 SKIP；grain=area 空块仍送审（不调模型判「该不该审」）
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Tuple

from audit_model_service.audit.clients import LlmClient, normalize_audit_result
from drawing_review_service.models.schemas import (
    AuditIssue,
    AuditResult,
    RuleDefinition,
    UnifiedDrawingModel,
)
from drawing_review_service.parse.field_locator import locate_text_field
from drawing_review_service.parse.summary import _load_text_coord_meta
from pipeline_shared.text_area import TEXT_AREA_LABELS
from pipeline_shared.text_regions import compute_text_area_regions, region_boxes_for_area
from pipeline_shared.text_rule_applicability import (
    TEXT_ITEM_GRAIN_AREAS,
    filter_title_block_rows_for_property,
    text_area_content_rows,
    text_area_data_is_empty,
    text_rule_audit_grain,
    text_rule_property,
)

# item 层级：按列表条目轮询（bom/revisions 行；title_block 字段行）
_ITEM_POLL_AREAS = TEXT_ITEM_GRAIN_AREAS

_EMPTY_VALUE_RULE = (
    "【空值判定 — 强制】若审核需求要求某字段符合某种格式、模式、枚举、非空或必填，"
    "则该字段值为 null、空字符串、仅空白、或占位符（如 —、-、／、无、N/A）时，"
    "**一律判为不符合**，必须 FAIL 并写入 issue_list；不得因「空着没写」而放过或视为通过。"
)

TEXT_AUDIT_SYSTEM = f"""你是工程图纸文本区域审核专家。
你必须仅依据提供的结构化 JSON 数据与用户审核需求进行判断，不得臆造图中不存在的内容。
你必须严格输出一个 JSON 对象，不得输出 Markdown 或其它说明文字。

输出 JSON 结构（字段名必须完全一致）：
{{
  "audit_status": "PASS 或 FAIL",
  "audit_summary": "审核结论说明（PASS 时必填：简要说明检查了哪些项、为何符合要求；FAIL 时可简述总体问题）",
  "issue_list": [
    {{"field_name": "出错字段或序号", "reason": "具体原因"}}
  ]
}}

规则：
- 全部符合要求时 audit_status 为 PASS，issue_list 为空数组，audit_summary 须写出具体通过依据
- 任一不符合时 audit_status 为 FAIL，issue_list 逐条列出问题，audit_summary 可概括主要问题
- audit_summary 与每条 reason 须简练，各不超过 150 字，只写结论依据，不要逐步推理
- field_name 应指向具体 label、序号或条目编号（明细表优先用「序号X 列名」，如「序号17-5 单重量」）
- {_EMPTY_VALUE_RULE}
"""

TEXT_AUDIT_SYSTEM_ROW = f"""你是工程图纸文本区域审核专家。
当前为明细栏/变更栏的 **单行（item）** 审核：只判断本行数据是否满足用户审核需求。
你必须仅依据提供的本行 JSON 与用户审核需求判断，不得臆造内容。
你必须严格输出一个 JSON 对象，不得输出 Markdown 或其它说明文字。

输出 JSON 结构（字段名必须完全一致）：
{{
  "audit_status": "PASS 或 FAIL",
  "audit_summary": "对本行的结论说明",
  "issue_list": [
    {{"field_name": "row:{{行下标}} 列名或字段", "reason": "具体原因"}}
  ]
}}

规则：
- 本行全部符合 → PASS，issue_list 为空
- 本行任一项不符合 → FAIL，issue_list 列出问题
- audit_summary 与每条 reason 须简练，各不超过 150 字
- field_name 必须以本行的 _item_ref 开头（如「row:2 数量」），便于定位
- {_EMPTY_VALUE_RULE}
"""


def _region_boxes_for_area(drawing: UnifiedDrawingModel, area: str) -> List[List[float]]:
    meta = _load_text_coord_meta(drawing.parse_artifacts or {})
    ta = drawing.text_areas
    regions = compute_text_area_regions(
        meta.get("crops") or [],
        meta.get("page_size") or {},
        title_block=ta.title_block,
        bom=ta.bom,
        revisions=ta.revisions,
        technical_requirements=ta.technical_requirements,
        additional_block=ta.additional_block,
    )
    boxes = region_boxes_for_area(regions, area)
    if boxes:
        return boxes
    return region_boxes_for_area(meta.get("text_area_regions") or {}, area)


def _context_lines(rule: RuleDefinition) -> List[str]:
    prov = rule.provenance or {}
    clause_ref = str(prov.get("clause_ref") or "").strip()
    section = str(prov.get("section_key") or "").strip()
    refs = rule.few_shot_examples.get("reference") or []
    lines: List[str] = []
    if clause_ref:
        lines.append(f"【标准条文位置】{clause_ref}")
    elif section:
        lines.append(f"【标准章节】{section}")
    if refs:
        ref_desc = "；".join(str(ex.description or "").strip() for ex in refs if ex.description) or "见规则说明图像"
        lines.append(f"【标准说明图像】{len(refs)} 张：{ref_desc}")
    return lines


def _row_item_ref(index: int) -> str:
    return f"row:{index}"


def _prepare_row_item(row: Any, index: int) -> Dict[str, Any]:
    """单行送审载荷：保留业务列，附加稳定 item 标识。"""
    if isinstance(row, dict):
        payload = {
            k: v
            for k, v in row.items()
            if not str(k).endswith("_box_page_norm") and not str(k).endswith("_ocr_line_indices")
        }
    else:
        payload = {"value": row}
    payload["_item_ref"] = _row_item_ref(index)
    payload["_row_index"] = index
    return payload


def _attach_issue_location(
    issue: AuditIssue,
    *,
    area: str,
    items: List[Any],
    region_boxes: List[List[float]],
    default_index: int = -1,
) -> None:
    fname = issue.field_name or ""
    loc = locate_text_field(area, items, fname) if fname else None
    if loc is not None:
        idx, bb = loc
        issue.field_index = idx
        if bb and not (bb[0] == bb[1] == bb[2] == bb[3] == 0.0):
            issue.box_page_norm = bb
        elif 0 <= idx < len(items) and isinstance(items[idx], dict):
            row_bb = items[idx].get("box_page_norm")
            if isinstance(row_bb, list) and len(row_bb) == 4:
                issue.box_page_norm = [float(x) for x in row_bb]
        if not issue.item_ref:
            issue.item_ref = _row_item_ref(idx)
        if issue.box_page_norm:
            return
    if default_index >= 0 and default_index < len(items):
        issue.field_index = default_index
        if not issue.item_ref:
            issue.item_ref = _row_item_ref(default_index)
        row = items[default_index]
        if isinstance(row, dict):
            row_bb = row.get("box_page_norm")
            if isinstance(row_bb, list) and len(row_bb) == 4:
                issue.box_page_norm = [float(x) for x in row_bb]
                return
    if region_boxes and not issue.box_page_norm:
        issue.box_page_norm = region_boxes[0]
        if len(region_boxes) > 1:
            issue.box_regions = region_boxes


def _area_audit_data_payload(area: str, data: Any) -> Any:
    """整区送审载荷：变更栏仅表头时不送全 null 假行，改为 header_only 摘要。"""
    if area != "revisions" or not isinstance(data, list):
        return data
    content = text_area_content_rows(data)
    if content:
        return content
    headers: List[str] = []
    for r in data:
        if not isinstance(r, dict):
            continue
        if isinstance(r.get("_headers"), list):
            for h in r["_headers"]:
                s = str(h).strip()
                if s and s not in headers:
                    headers.append(s)
        elif r.get("_header_only"):
            for k in r.keys():
                sk = str(k)
                if sk.startswith("_") or sk in {
                    "ocr_line_indices",
                    "box_page_norm",
                    "box_page",
                    "box_crop",
                    "box",
                    "is_inferred",
                }:
                    continue
                if sk not in headers:
                    headers.append(sk)
    if headers or any(isinstance(r, dict) and r.get("_header_only") for r in data):
        return {
            "_header_only": True,
            "headers": headers,
            "rows": [],
            "note": "变更栏仅有表头、无变更记录内容",
        }
    return data


def _run_whole_area_audit(
    rule: RuleDefinition,
    drawing: UnifiedDrawingModel,
    llm: LlmClient,
    *,
    area: str,
    data: Any,
    t0: float,
) -> AuditResult:
    area_label = TEXT_AREA_LABELS.get(area, area)
    context_lines = _context_lines(rule)
    payload = _area_audit_data_payload(area, data)
    user_prompt = (
        f"【审核目标区域】{area_label}（键名: {area}）\n\n"
        f"【用户审核需求】\n{rule.effective_audit_prompt()}\n"
    )
    if context_lines:
        user_prompt += "\n" + "\n".join(context_lines) + "\n"
    user_prompt += (
        f"\n【该区域结构化数据 JSON】\n"
        f"{json.dumps(payload, ensure_ascii=False, indent=2)}"
    )

    raw_obj = llm.chat_json(TEXT_AUDIT_SYSTEM, user_prompt)
    status, issues_raw, audit_summary, _ = normalize_audit_result(raw_obj)
    items = data if isinstance(data, list) else []
    region_boxes = _region_boxes_for_area(drawing, area)
    issues: List[AuditIssue] = []
    for i in issues_raw:
        fname = str(i.get("field_name") or "")
        issue = AuditIssue(field_name=fname, reason=str(i.get("reason") or ""), target_area=area)
        _attach_issue_location(issue, area=area, items=items, region_boxes=region_boxes)
        issues.append(issue)

    return AuditResult(
        rule_id=rule.rule_id,
        rule_name=rule.name,
        rule_type=rule.rule_type.value,
        target=area,
        severity=rule.severity.value if hasattr(rule.severity, "value") else str(rule.severity),
        audit_status=status,  # type: ignore[arg-type]
        issue_list=issues,
        audit_summary=audit_summary,
        raw_response=json.dumps(raw_obj, ensure_ascii=False),
        elapsed_sec=time.perf_counter() - t0,
        batch_count=1,
    )


def _audit_one_table_row(
    llm: LlmClient,
    *,
    area: str,
    area_label: str,
    audit_prompt: str,
    context_lines: List[str],
    row_index: int,
    row_payload: Dict[str, Any],
) -> Tuple[str, List[Dict[str, str]], str, Dict[str, Any]]:
    item_ref = _row_item_ref(row_index)
    user_prompt = (
        f"【审核目标区域】{area_label}（键名: {area}）\n"
        f"【本行 item】{item_ref}（共审本行，勿引用其它行）\n\n"
        f"【用户审核需求】\n{audit_prompt}\n"
    )
    if context_lines:
        user_prompt += "\n" + "\n".join(context_lines) + "\n"
    user_prompt += (
        f"\n【本行结构化数据 JSON】\n"
        f"{json.dumps(row_payload, ensure_ascii=False, indent=2)}"
    )
    raw_obj = llm.chat_json(TEXT_AUDIT_SYSTEM_ROW, user_prompt)
    status, issues_raw, summary, _ = normalize_audit_result(raw_obj)
    # 强制 field_name 带上 item_ref，便于定位
    fixed: List[Dict[str, str]] = []
    for it in issues_raw:
        fname = str(it.get("field_name") or "").strip()
        if fname and item_ref not in fname and not fname.startswith("row:"):
            fname = f"{item_ref} {fname}"
        elif not fname:
            fname = item_ref
        fixed.append(
            {
                "field_name": fname,
                "annotation_id": str(it.get("annotation_id") or ""),
                "crop_path": str(it.get("crop_path") or ""),
                "reason": str(it.get("reason") or ""),
            }
        )
    return status, fixed, summary, raw_obj if isinstance(raw_obj, dict) else {}


def _run_table_row_poll_audit(
    rule: RuleDefinition,
    drawing: UnifiedDrawingModel,
    llm: LlmClient,
    *,
    area: str,
    rows: List[Any],
    t0: float,
) -> AuditResult:
    """按条目轮询：bom/revisions=行；title_block=字段 KV（可由 property 限定）。"""
    area_label = TEXT_AREA_LABELS.get(area, area)
    context_lines = _context_lines(rule)
    audit_prompt = rule.effective_audit_prompt()
    prop = text_rule_property(rule) if area in ("title_block", "additional_block") else ""
    if prop and prop != "__all__":
        context_lines = list(context_lines) + [f"【本规则仅审字段】label={prop}"]
    region_boxes = _region_boxes_for_area(drawing, area)

    all_issues: List[AuditIssue] = []
    item_details: List[Dict[str, str]] = []
    raw_parts: List[Dict[str, Any]] = []
    pass_summaries: List[str] = []
    fail_summaries: List[str] = []
    any_fail = False

    if not rows:
        # 无数据行：未送审，代码直接 SKIP（不调 LLM）
        return AuditResult(
            rule_id=rule.rule_id,
            rule_name=rule.name,
            rule_type=rule.rule_type.value,
            target=area,
            severity=rule.severity.value if hasattr(rule.severity, "value") else str(rule.severity),
            audit_status="SKIP",
            issue_list=[],
            audit_summary=f"{area_label}无数据行，跳过逐行审核",
            raw_response="{}",
            elapsed_sec=time.perf_counter() - t0,
            batch_count=0,
        )

    for idx, row in enumerate(rows):
        payload = _prepare_row_item(row, idx)
        status, issues_raw, summary, raw_obj = _audit_one_table_row(
            llm,
            area=area,
            area_label=area_label,
            audit_prompt=audit_prompt,
            context_lines=context_lines,
            row_index=idx,
            row_payload=payload,
        )
        raw_parts.append({"item_ref": _row_item_ref(idx), "result": raw_obj})
        item_details.append(
            {
                "annotation_id": "",
                "field_name": (
                    str((row.get("label") if isinstance(row, dict) else "") or "").strip()
                    or _row_item_ref(idx)
                ),
                "item_ref": _row_item_ref(idx),
                "target_area": area,
                "item_status": status,
                "reason": summary or ("通过" if status == "PASS" else "不通过"),
            }
        )
        if status == "FAIL":
            any_fail = True
            if summary:
                fail_summaries.append(f"{_row_item_ref(idx)}: {summary}")
            for it in issues_raw:
                issue = AuditIssue(
                    field_name=str(it.get("field_name") or _row_item_ref(idx)),
                    reason=str(it.get("reason") or ""),
                    target_area=area,
                    item_ref=_row_item_ref(idx),
                )
                _attach_issue_location(
                    issue,
                    area=area,
                    items=rows,
                    region_boxes=region_boxes,
                    default_index=idx,
                )
                all_issues.append(issue)
        else:
            if summary:
                pass_summaries.append(f"{_row_item_ref(idx)}: {summary}")

    n = len(rows)
    n_fail = sum(1 for d in item_details if d.get("item_status") == "FAIL")
    n_pass = n - n_fail
    if any_fail:
        audit_summary = (
            f"{area_label}逐行审核：共 {n} 行，通过 {n_pass}，不通过 {n_fail}。"
            + ((" " + "；".join(fail_summaries[:8])) if fail_summaries else "")
        )
        overall = "FAIL"
    else:
        audit_summary = (
            f"{area_label}逐行审核：共 {n} 行全部通过。"
            + ((" " + "；".join(pass_summaries[:5])) if pass_summaries else "")
        )
        overall = "PASS"

    return AuditResult(
        rule_id=rule.rule_id,
        rule_name=rule.name,
        rule_type=rule.rule_type.value,
        target=area,
        severity=rule.severity.value if hasattr(rule.severity, "value") else str(rule.severity),
        audit_status=overall,  # type: ignore[arg-type]
        issue_list=all_issues,
        item_details=item_details,
        audit_summary=audit_summary,
        raw_response=json.dumps(raw_parts, ensure_ascii=False),
        elapsed_sec=time.perf_counter() - t0,
        batch_count=n,
    )


def run_text_audit(
    rule: RuleDefinition,
    drawing: UnifiedDrawingModel,
    llm: LlmClient,
) -> AuditResult:
    """文本审核入口。

    空块适用性纯代码：item + 空 → SKIP；area + 空 → 仍送审。不调用模型判断该不该审。
    """
    t0 = time.perf_counter()
    area = rule.target_area_or_class
    data = drawing.text_areas.get_area(area)
    grain = text_rule_audit_grain(rule)
    area_label = TEXT_AREA_LABELS.get(area, area)

    if text_area_data_is_empty(data) and grain == "item":
        return AuditResult(
            rule_id=rule.rule_id,
            rule_name=rule.name,
            rule_type=rule.rule_type.value,
            target=area,
            severity=rule.severity.value if hasattr(rule.severity, "value") else str(rule.severity),
            audit_status="SKIP",
            issue_list=[],
            audit_summary=f"{area_label}无内容，item 层级规则跳过审核",
            raw_response=json.dumps({"note": "item_grain_empty_area_skip"}, ensure_ascii=False),
            elapsed_sec=time.perf_counter() - t0,
            batch_count=0,
        )

    if area in _ITEM_POLL_AREAS and grain == "item":
        rows = data if isinstance(data, list) else []
        if area in ("title_block", "additional_block"):
            rows = filter_title_block_rows_for_property(rows, text_rule_property(rule))
        else:
            # 明细/变更：跳过仅表头占位与全空行，不逐条审假空值
            rows = text_area_content_rows(rows)
        return _run_table_row_poll_audit(
            rule, drawing, llm, area=area, rows=rows, t0=t0
        )

    return _run_whole_area_audit(
        rule, drawing, llm, area=area, data=data, t0=t0
    )
