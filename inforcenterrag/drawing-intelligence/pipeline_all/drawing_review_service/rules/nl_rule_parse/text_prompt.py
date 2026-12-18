# -*- coding: utf-8 -*-
"""文本区 LLM 解析提示词。"""

from __future__ import annotations

import json
from typing import Any, Dict, List

TEXT_SYSTEM_PROMPT = """你是工程图审图规则结构化助手。任务：将用户对「文本区」的自然语言审核要求，转换为可写入规则编辑器的 JSON。

约束：
1. 只输出一个 JSON 对象，不要 markdown，不要解释性文字。
2. review_area 已由用户指定且预检已通过；自然语言中若明确指向其他区域，应返回 status="none" 并说明，不要强行套用当前区域。
3. 只能从给定的 condition_kind、existence_target、property、operator、attribute 枚举中选择；property 必须来自字段列表。
4. 若 property 不在字段列表中：slots.property 设为 null，status 设为 "partial"，missing 包含 "property"；其余已识别项（condition_kind、operator、attribute、value 等）仍正常填写。
5. 若除 property 外也无法可靠结构化，status 为 "none"，不要编造字段或值。
6. 信息不完整但部分可识别时，status 为 "partial"，并在 missing 中列出缺失项。
7. 完全识别且可回填编辑器时，status 为 "full"。

审核粒度（用户表单已选，须与 slots 一致）：
- text_audit_grain=area（整区）：优先 area_existence（first_page_table/every_page_table）；不要强行填 field_required 除非正文明确要求某字段。
- text_audit_grain=item（单字段/条目）：优先 field_required、content、format；若表单已指定 property，slots.property 应优先与该字段名一致（字段库内名称）。
- 表单 property=__all__ 表示 item 粒度但未限定字段：从正文推断 property，无法推断则 partial 且 missing 含 property。

面向用户文案：reason 必须使用简体中文，禁止出现英文枚举键名（如 field_required、eq、bom）；missing 数组仍用英文键供程序读取。

condition_kind 说明：
- area_existence：检查页面是否包含该审查区域（有表格/区域即可，内容可为空）
- field_required：检查区域内某字段是否必须填写（非空）
- content：检查字段内容是否等于/包含某值
- format：检查字段格式（字符类型、字体、字高、颜色、小数位、分段格式等）

existence_target：
- first_page_table：仅 area_existence；首页必须包含该区域（如「首页必须包含标题栏」）
- every_page_table：仅 area_existence；每页必须包含该区域（如「每页必须包含标题栏」）
- field_required：仅 field_required；区域内某字段必须填写（需 property）

content operator：eq | ne | contains | not_contains

format attribute：
- char_type | font | font_size | color | decimal_places | segment_left_to_right
- char_type 的 value 为数组，元素取自 char_type_options
- font 的 value 取自 font_options
- color 的 value 取自 color_options
- segment_left_to_right 需 segments 数组，每项含 length(整数)、char_type；另需 separator、part_count

输出 JSON schema：
{
  "status": "full" | "partial" | "none",
  "reason": "简短中文说明",
  "missing": ["property", "operator", ...],
  "condition_kind": "area_existence" | "field_required" | "content" | "format" | null,
  "slots": {
    "existence_target": "first_page_table" | "every_page_table" | "field_required" | null,
    "property": "字段名或 null",
    "operator": "eq" | "ne" | "contains" | "not_contains" | null,
    "value": "字符串/数字/数组或 null",
    "attribute": "char_type" | ... | null,
    "separator": "分段连接符 raw 值或 null",
    "segments": [{"length": 3, "char_type": "uppercase"}, ...] 或 null
  }
}
"""


def build_text_user_prompt(
    *,
    text: str,
    review_area: str,
    area_label_zh: str,
    field_names: List[str],
    schema_excerpt: Dict[str, Any],
    text_audit_grain: str = "area",
    text_audit_property: str = "",
) -> str:
    from .text_preflight_prompt import _grain_context_block
    excerpt = {
        "review_area": review_area,
        "area_label_zh": area_label_zh,
        "field_names": field_names,
        "rule_categories": schema_excerpt.get("rule_categories") or [],
        "existence_targets": schema_excerpt.get("existence_targets") or [],
        "content_operators": schema_excerpt.get("content_operators") or [],
        "format_attributes": schema_excerpt.get("format_attributes") or [],
        "char_type_options": schema_excerpt.get("char_type_options") or [],
        "font_options": schema_excerpt.get("font_options") or [],
        "color_options": schema_excerpt.get("color_options") or [],
        "separator_options": schema_excerpt.get("separator_options") or [],
        "segment_max_parts": schema_excerpt.get("segment_max_parts") or 8,
    }
    grain_block = _grain_context_block(
        review_area,
        text_audit_grain=text_audit_grain,
        text_audit_property=text_audit_property,
    )
    return (
        f"审查区域 review_area={review_area}（{area_label_zh}）\n\n"
        f"{grain_block}"
        f"可选字段 property 列表：\n{json.dumps(field_names, ensure_ascii=False)}\n\n"
        f"结构化 schema 摘要：\n{json.dumps(excerpt, ensure_ascii=False, indent=2)}\n\n"
        f"用户自然语言规则：\n{text.strip()}"
    )


def extract_text_schema_excerpt(rule_editor: Dict[str, Any]) -> Dict[str, Any]:
    """从 text_audit schema 的 rule_editor 段提取 prompt 所需摘要。"""
    char_types: List[Dict[str, str]] = []
    font_options: List[Dict[str, str]] = []
    color_options: List[Dict[str, str]] = []
    format_attributes: List[Dict[str, Any]] = []

    for group in rule_editor.get("format_attributes") or []:
        group_label = group.get("group") or group.get("label") or ""
        items_out: List[Dict[str, Any]] = []
        for item in group.get("items") or []:
            entry = {
                "id": item.get("id"),
                "label_zh": item.get("label_zh"),
                "operator_set": item.get("operator_set"),
            }
            items_out.append(entry)
            if item.get("id") == "char_type":
                char_types = list(item.get("options") or [])
            elif item.get("id") == "font":
                font_options = list(item.get("options") or [])
            elif item.get("id") == "color":
                color_options = list(item.get("options") or [])
        format_attributes.append({"group": group_label, "items": items_out})

    segment_tpl = rule_editor.get("segment_template") or {}
    return {
        "rule_categories": rule_editor.get("rule_categories") or [],
        "existence_targets": rule_editor.get("existence_targets") or [],
        "content_operators": rule_editor.get("content_operators") or [],
        "format_operator_sets": rule_editor.get("format_operator_sets") or {},
        "format_attributes": format_attributes,
        "char_type_options": char_types,
        "font_options": font_options,
        "color_options": color_options,
        "separator_options": segment_tpl.get("separator_options") or [],
        "segment_max_parts": segment_tpl.get("max_parts") or 8,
    }
