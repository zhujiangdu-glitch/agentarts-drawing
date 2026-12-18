# -*- coding: utf-8 -*-
"""绘图区 LLM 结构化解析提示词。"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from .drawing_schema import (
    find_enum_value_param,
    find_subtype_enum_fields,
    guess_enum_context_hint,
)


DRAWING_SYSTEM_PROMPT = """你是工程图审图规则结构化助手。任务：将用户对「绘图区」某类尺寸标注的自然语言审核要求，转换为可写入规则编辑器的 JSON。

约束：
1. 只输出一个 JSON 对象，不要 markdown，不要解释性文字。
2. 预检已识别 dimension_type_id 与 parse_mode；slots 中的 id 必须来自给定 schema，不要编造。
3. parse_mode=simple：param_id 为 kind=field 的一级参数 id，audit_item_id 与 param_id 相同或省略。
4. parse_mode=subtype_enum：param_id 为 schema 中的 subtype_enum_field（kind=field, type=enum）；audit_item_id 与 param_id 相同或省略；operator 使用 contains（等于某子类型）或 not_contains（不得为某子类型）；value 为 options 中的 value 或 label_zh，单选时可为字符串，多选时为数组。
5. parse_mode=enum_context：param_id 为 enum_value id；audit_item_id 为其 children 中的 field id；不得将 enum_value 自身作为 audit_item_id。
6. 若 schema 中 context_resolved=true（仅 enum_context）：param_id 使用 fixed_param_id，再选 audit_item_id、operator、value。
7. operator 必须从给定 operators 列表中选择；empty/not_empty 时 value 为 null。

status 判定（必须严格遵守；优先 partial，不要轻易 none）：
8. status="full"：param_id（及 enum_context 下的 audit_item_id）、operator、以及需要取值时的 value 均可从 schema 可靠填出；missing=[]。
9. status="partial"：审核对象能对上 schema 中至少一个字段，但条件不完整或个别槽位不确定。此时必须：
   - 把已识别出的槽位写入 slots（能填就填，不要因缺一项就把全部置 null）；
   - missing 只列出仍缺失或不确定的键（如 ["value"]、["operator","value"]、["audit_item_id"]）；
   - 未识别的槽位才为 null。
   典型应输出 partial 的情况：
   - 已确定参数，缺比较值：如「半径必须大于」→ param_id=半径字段，operator=gt，value=null，missing=["value"]；
   - 已确定参数，缺运算符与值：如「半径标注的半径」→ 填 param_id，operator/value=null，missing=["operator","value"]；
   - 已确定子类型与二级参数，缺运算符或值：如「圆度的公差带宽度」→ 填 param_id/audit_item_id，缺的放 missing；
   - 已确定参数与运算符，阈值模糊无法落到具体数字/枚举选项：填已识别项，value=null，missing=["value"]；
   - 表述笼统但能唯一映射到该尺寸类别下的默认主参数（如半径标注→半径字段），仍应回填 param_id，其余缺失用 partial。
10. status="none"：仅当无法映射到 schema 中任何可用字段，或规则与当前尺寸类别/schema 根本不兼容时使用。此时 slots 中 param_id/audit_item_id/operator/value 均可为 null。
   典型才用 none 的情况：
   - 完全无法判断在审哪个参数，且不能合理落到该类的默认主参数。
   禁止：只要认出了 schema 中的某个参数，就不要输出 none；应输出 partial 并回填已识别槽位。

输出 JSON schema：
{
  "status": "full" | "partial" | "none",
  "reason": "简短中文说明",
  "missing": ["param_id", "audit_item_id", "operator", "value", ...],
  "slots": {
    "dimension_type_id": "与预检一致",
    "param_id": "一级参数 id 或 null",
    "audit_item_id": "simple/subtype_enum 下与 param_id 相同或省略；enum_context 下为二级 field id",
    "operator": "eq | ne | gt | gte | lt | lte | contains | not_contains | empty | not_empty | null",
    "value": "数字/字符串/字符串数组或 null"
  }
}

reason 字段（面向业务用户，一句话）：
- 必须使用简短简体中文，例如：「已识别为粗糙度大小等于 1.6」。
- 禁止出现任何英文字母、英文缩写或内部键名（如 schema、float、eq、param_id、operator、parse_mode、roughness_value 等）。
- 参数名只用 schema 中的 label_zh（中文），不要写 id 或类型名。
"""


def _compact_param(param: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "id": param.get("id"),
        "label_zh": param.get("label_zh"),
        "kind": param.get("kind"),
    }
    if param.get("type"):
        out["type"] = param.get("type")
    if param.get("kind") == "enum_value":
        out["value"] = param.get("value")
        children = []
        for child in param.get("children") or []:
            if child.get("kind") != "field":
                continue
            children.append(
                {
                    "id": child.get("id"),
                    "label_zh": child.get("label_zh"),
                    "type": child.get("type"),
                }
            )
        if children:
            out["children"] = children
    elif param.get("type") == "enum":
        out["options"] = [
            {"value": o.get("value"), "label_zh": o.get("label_zh")}
            for o in (param.get("options") or [])
        ]
    return out


def _filter_operators_for_param_types(
    operators: List[Dict[str, Any]],
    param_types: List[str],
) -> List[Dict[str, Any]]:
    """仅保留适用于当前审核项类型的运算符。"""
    if not param_types:
        return operators
    type_set = set(param_types)
    type_set.add("number")
    filtered: List[Dict[str, Any]] = []
    for op in operators or []:
        applicable = op.get("applicable_types") or op.get("types") or []
        if not applicable:
            filtered.append(op)
            continue
        if any(t in type_set or (t in ("float", "integer") and "number" in applicable) for t in type_set):
            filtered.append(
                {
                    "id": op.get("id"),
                    "label_zh": op.get("label_zh"),
                    "applicable_types": applicable,
                }
            )
    return filtered or list(operators or [])


def _slice_params_by_context(
    level1: List[Dict[str, Any]],
    enum_hint: str,
) -> tuple[List[Dict[str, Any]], bool, Optional[str]]:
    """enum 上下文已确定时，只保留匹配的 enum_value 分支。"""
    if not enum_hint:
        return level1, False, None
    matched = find_enum_value_param(level1, enum_hint)
    if not matched:
        return level1, False, None
    return [matched], True, str(matched.get("id") or "")


def extract_drawing_schema_excerpt(
    dim_type: Dict[str, Any],
    operators: List[Dict[str, Any]],
    *,
    preflight: Optional[Dict[str, Any]] = None,
    text: str = "",
) -> Dict[str, Any]:
    """为单个尺寸类别构建 LLM 用 schema 摘要。"""
    level1 = [p for p in (dim_type.get("parameters") or []) if p.get("level") == 1]
    dim_id = str(dim_type.get("id") or "")

    parse_mode = str((preflight or {}).get("parse_mode") or "").strip()
    if not parse_mode:
        parse_mode = "enum_context" if any(p.get("kind") == "enum_value" for p in level1) else "simple"

    subtype_fields = find_subtype_enum_fields(level1)
    subtype_field = subtype_fields[0] if len(subtype_fields) == 1 else None
    enum_parent_label = subtype_field.get("label_zh") if subtype_field else None

    enum_hint = str((preflight or {}).get("enum_context_hint") or "").strip()
    subtype_hint = str((preflight or {}).get("subtype_value_hint") or "").strip()

    context_resolved = False
    fixed_param_id: Optional[str] = None

    if parse_mode == "subtype_enum":
        compact_params = [_compact_param(p) for p in subtype_fields]
        field_id = str(subtype_field.get("id") or "") if subtype_field else None
        return {
            "dimension_type_id": dim_id,
            "label_zh": dim_type.get("label_zh"),
            "parse_mode": parse_mode,
            "subtype_enum_field_id": field_id,
            "subtype_enum_field_label": enum_parent_label,
            "subtype_value_hint": subtype_hint or None,
            "parameters": compact_params,
            "operators": _filter_operators_for_param_types(operators, ["enum"]),
        }

    if parse_mode == "enum_context":
        if not enum_hint and text:
            enum_hint = guess_enum_context_hint(text, [dim_type], dim_id) or ""
        sliced, context_resolved, fixed_param_id = _slice_params_by_context(level1, enum_hint)
        compact_params = [_compact_param(p) for p in sliced]
    else:
        compact_params = [_compact_param(p) for p in level1 if p.get("kind") == "field"]

    param_types: List[str] = []
    for p in compact_params:
        if p.get("kind") == "enum_value":
            for child in p.get("children") or []:
                if child.get("type"):
                    param_types.append(str(child.get("type")))
        elif p.get("type"):
            param_types.append(str(p.get("type")))

    op_out = _filter_operators_for_param_types(operators, param_types)

    out: Dict[str, Any] = {
        "dimension_type_id": dim_id,
        "label_zh": dim_type.get("label_zh"),
        "parse_mode": parse_mode,
        "enum_context_field_label": enum_parent_label,
        "enum_context_hint": enum_hint or None,
        "parameters": compact_params,
        "operators": op_out,
    }
    if context_resolved:
        out["context_resolved"] = True
        out["fixed_param_id"] = fixed_param_id
    return out


def build_drawing_user_prompt(
    *,
    text: str,
    preflight: Dict[str, Any],
    schema_excerpt: Dict[str, Any],
) -> str:
    parse_mode = schema_excerpt.get("parse_mode") or preflight.get("parse_mode")
    hint_line = ""
    if parse_mode == "subtype_enum":
        field_label = schema_excerpt.get("subtype_enum_field_label") or "类型"
        hint = schema_excerpt.get("subtype_value_hint") or preflight.get("subtype_value_hint")
        if hint:
            hint_line = f"\n预检：{field_label} = {hint}（parse_mode=subtype_enum）"
        else:
            hint_line = f"\n预检：parse_mode=subtype_enum，约束字段「{field_label}」"
    elif schema_excerpt.get("context_resolved"):
        hint = schema_excerpt.get("enum_context_hint") or preflight.get("enum_context_hint")
        hint_line = f"\n已确定子类型：{hint}（param_id={schema_excerpt.get('fixed_param_id')}）"
    elif preflight.get("enum_context_hint"):
        hint_line = f"\n预检提示：{preflight.get('enum_context_hint')}"

    if parse_mode == "subtype_enum":
        schema_label = "子类型枚举字段 schema"
    elif schema_excerpt.get("context_resolved"):
        schema_label = "该子类型可配置参数"
    else:
        schema_label = "该尺寸类别结构化 schema"

    return (
        f"审查区域：绘图区\n"
        f"预检尺寸类别：{preflight.get('dimension_type_id')}（{preflight.get('dimension_type_label_zh')}）"
        f"{hint_line}\n\n"
        f"{schema_label}：\n"
        f"{json.dumps(schema_excerpt, ensure_ascii=False, indent=2)}\n\n"
        f"用户自然语言规则：\n{text.strip()}"
    )
