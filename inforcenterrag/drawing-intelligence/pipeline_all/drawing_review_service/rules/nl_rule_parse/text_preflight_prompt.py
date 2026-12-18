# -*- coding: utf-8 -*-
"""文本区规则解析前 — LLM 预检提示词。"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Tuple

# 兜底目录（配置不可用时）；正式运行由 rule_data_model.enums.review_area 注入
VALID_REVIEW_AREAS = [
    {"id": "title_block", "label_zh": "标题栏", "structured_entry": True},
    {"id": "bom", "label_zh": "明细栏", "structured_entry": True},
    {"id": "revisions", "label_zh": "变更栏", "structured_entry": True},
    {
        "id": "technical_requirements",
        "label_zh": "技术要求",
        "structured_entry": False,
        "structured_entry_hint_zh": "技术要求规则建议使用自然语言录入；结构化编辑不可用。",
    },
    {"id": "additional_block", "label_zh": "附加栏", "structured_entry": True},
    {"id": "drawing_area", "label_zh": "绘图区", "structured_entry": True},
]

# 与前端 syncRuleReviewAreaUI 一致：自然语言下可选「整区 / 单字段」
GRAIN_SUPPORTED_TEXT_AREAS = frozenset({"title_block", "bom", "revisions", "additional_block"})
PROPERTY_SELECTABLE_TEXT_AREAS = frozenset({"title_block", "additional_block"})

TEXT_AUDIT_GRAIN_LABELS = {
    "area": "整区（按区域整体审核）",
    "item": "单字段/条目（按单元格或明细行等待审核对象）",
}


def normalize_text_audit_context(
    review_area: str,
    text_audit_grain: str = "",
    text_audit_property: str = "",
) -> Tuple[str, str]:
    """归一化表单上的审核粒度与字段（供预检注入）。"""
    area = str(review_area or "").strip()
    grain = str(text_audit_grain or "area").strip().lower()
    if grain not in ("area", "item"):
        grain = "area"
    prop = str(text_audit_property or "").strip()
    if area not in GRAIN_SUPPORTED_TEXT_AREAS:
        return "area", ""
    if grain == "area":
        return "area", ""
    if area in PROPERTY_SELECTABLE_TEXT_AREAS:
        if prop in ("", "__all__"):
            return "item", prop or "__all__"
        return "item", prop
    return "item", ""


TEXT_PREFLIGHT_SYSTEM_PROMPT = """你是工程图审图规则录入助手。任务：在用户提交自然语言后、结构化解析之前，做预检判断。

预检负责三件事：
1. 输入是否像一条「审图审核规则」（有检查对象、条件、通过/不通过语义），而非闲聊、纯描述、操作说明。
2. 规则描述是否与用户已选的审查图纸区域（review_area）一致。
3. 规则描述是否与用户已选的「审核粒度」（text_audit_grain）及限定字段（若有）一致。

是否支持结构化录入由配置中的 structured_entry 决定，不要臆造：
- structured_entry=true：预检通过后可进入结构化解析。
- structured_entry=false：该区域不走结构化解析，但仍必须完成上述 1、2、3 判断。

区域一致性（area_consistent）：
- 若文本明确指向某一区域（含同义表述），应与所选 review_area 一致；不一致则 area_consistent=false。
- 若文本涉及多个区域，或无法拆成单区域规则，则 area_consistent=false。
- 若文本未明确提区域，仅描述条件，且可合理落在所选 review_area 下，则 area_consistent=true。
- 若所选为 drawing_area，但文本明显是文本区字段/表格规则，则 area_consistent=false。

审核粒度一致性（grain_consistent，仅文本区 title_block/bom/revisions/additional_block 需判断；其它区域可省略或恒为 true）：
- text_audit_grain=area（整区）：规则针对该区域整体、或区域内不指定单一字段的条件（如区域须存在、整表须满足某类要求）。不要求必须写出具体字段名。
- text_audit_grain=item（单字段/条目）：规则应针对某一字段、列、单元格或明细行级对象；若用户表单已指定 property（字段名），正文应明确或可合理推断为在审该字段（同义词可接受）；若明显在审其它字段或其它区域，则 grain_consistent=false。
- property 为 __all__ 表示用户选了 item 粒度但未限定具体字段：正文应像「单字段/条目级」规则；若明显是整区描述且无字段指向，可 grain_consistent=false 并建议改选「整区」或补充字段名。

passed 判定：
- passed=true 当且仅当：is_rule_like=true 且 area_consistent=true 且 grain_consistent=true（未提供粒度上下文时 grain_consistent 视为 true）。
- 不得因「缺少具体字段名 / 无法一次 full 解析」而 passed=false。
- 不得仅因 structured_entry=false 而拒判 is_rule_like 或 area_consistent。
- passed=false 用于：不像规则、区域冲突、粒度/字段冲突、多区域不可拆分等。

面向用户的文案（reason、suggestions）：
- 必须使用简体中文，简短通俗。
- 禁止在 reason/suggestions 中出现英文枚举键、JSON 字段名、技术 id（如 bom、title_block、field_required、parse_mode、eq）。
- 区域请用中文名（如「明细栏」「标题栏」）；粒度请用「整区」「单字段」等中文表述。

输出要求：只输出一个 JSON 对象，不要 markdown。

{
  "passed": true | false,
  "is_rule_like": true | false,
  "area_consistent": true | false,
  "grain_consistent": true | false,
  "detected_areas": ["bom"],
  "reason": "一句中文总结",
  "suggestions": ["给用户的可执行建议，0-3 条；passed=true 时必须为 []"]
}

detected_areas 仅填区域 id 数组（供程序使用）；reason/suggestions 仍须全中文。

passed=true 时 suggestions=[]。"""


def _grain_context_block(
    review_area: str,
    *,
    text_audit_grain: str,
    text_audit_property: str,
) -> str:
    grain, prop = normalize_text_audit_context(review_area, text_audit_grain, text_audit_property)
    if review_area not in GRAIN_SUPPORTED_TEXT_AREAS:
        return ""
    grain_label = TEXT_AUDIT_GRAIN_LABELS.get(grain, grain)
    lines = [
        "用户表单上的审核粒度（须与规则正文一致）：",
        f"- text_audit_grain={grain}（{grain_label}）",
    ]
    if grain == "item":
        if prop and prop != "__all__":
            lines.append(f"- 限定字段 property={prop}（规则应针对该字段或可同义识别）")
        elif prop == "__all__":
            lines.append("- 限定字段：未指定具体字段（__all__），正文应体现单字段/条目级审核对象")
        else:
            lines.append("- 限定字段：未指定（明细栏/变更栏等 item 粒度下可不限定单一 property）")
    lines.append("")
    return "\n".join(lines)


def build_text_preflight_user_prompt(
    *,
    text: str,
    review_area: str,
    area_label_zh: str,
    review_area_catalog: Optional[List[Dict[str, Any]]] = None,
    text_audit_grain: str = "area",
    text_audit_property: str = "",
) -> str:
    catalog = review_area_catalog or VALID_REVIEW_AREAS
    compact = []
    for item in catalog:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        row: Dict[str, Any] = {
            "id": item.get("id"),
            "label_zh": item.get("label_zh") or item.get("id"),
            "structured_entry": bool(item.get("structured_entry", True)),
        }
        hint = str(item.get("structured_entry_hint_zh") or "").strip()
        if hint and not row["structured_entry"]:
            row["structured_entry_hint_zh"] = hint
        compact.append(row)

    selected = next((x for x in compact if x.get("id") == review_area), None)
    selected_line = ""
    if selected is not None:
        se = selected.get("structured_entry", True)
        selected_line = (
            f"当前所选区域 structured_entry={'true' if se else 'false'}"
            + (
                f"；提示：{selected.get('structured_entry_hint_zh')}"
                if not se and selected.get("structured_entry_hint_zh")
                else ""
            )
            + "\n"
            + (
                "请仍判断是否像审图规则、是否与该区域一致；不要仅因不支持结构化而拒判为规则。\n\n"
                if not se
                else "\n"
            )
        )

    grain_block = _grain_context_block(
        review_area,
        text_audit_grain=text_audit_grain,
        text_audit_property=text_audit_property,
    )

    return (
        f"用户所选审查区域：review_area={review_area}（{area_label_zh}）\n"
        f"{selected_line}"
        f"{grain_block}"
        f"可选区域对照（含 structured_entry）：\n"
        f"{json.dumps(compact, ensure_ascii=False, indent=2)}\n\n"
        f"用户输入的自然语言规则：\n{text.strip()}"
    )
