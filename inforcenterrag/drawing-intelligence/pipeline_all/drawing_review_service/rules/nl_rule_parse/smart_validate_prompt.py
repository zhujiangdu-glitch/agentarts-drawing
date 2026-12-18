# -*- coding: utf-8 -*-
"""自然语言规则「智能理解」提示词：解释判定边界并给出通过/不通过/跳过样例（不做输入校验）。"""

from __future__ import annotations

import json
from typing import Any, Dict, Optional

VALID_REVIEW_AREAS = [
    {"id": "title_block", "label_zh": "标题栏"},
    {"id": "bom", "label_zh": "明细栏"},
    {"id": "revisions", "label_zh": "变更栏"},
    {"id": "technical_requirements", "label_zh": "技术要求"},
    {"id": "additional_block", "label_zh": "附加栏"},
    {"id": "drawing_area", "label_zh": "绘图区"},
]

SMART_VALIDATE_SYSTEM_PROMPT = """你是二维工程图智能审图助手。任务：解释用户自然语言审图规则的判定边界，并给出通过/不通过/跳过（不适用）样例。

重要：本步骤不做「是否像规则 / 区域是否一致」等校验——这些已在预检完成。无论输入是否完美，你都应尽力按用户表述理解规则并生成边界样例；不要输出拒判、不要建议用户先改区域或改写成规则。

要求：必须使用简洁通俗的中文，不要堆砌专业术语，不要写复杂长句。只输出一个 JSON 对象，不要 markdown，不要解释性文字。

区域 id 含义（仅作理解上下文）：
- title_block：标题栏字段/表格
- bom：明细栏（含 BOM、零件表、明细表等）
- revisions：变更栏
- technical_requirements：技术要求条文
- additional_block：附加栏（图框外左缘竖条等）
- drawing_area：绘图区尺寸/标注

输出内容：
- thinking：3～6 步，说明如何理解规则、如何区分「适用对象」与「通过/不通过条件」，以及如何构造三类样例。
- pass_examples / fail_examples / skip_examples 各 1～4 条；label 概括要点，sample 为具体场景（文字描述即可，不必真实图片）。
- summary：1～2 句概括规则边界（适用谁、何时跳过、何时通过/不通过）。
- suggestions 必须为 []（本步骤不给修改建议）。
- 若规则含糊或有多种解读，在 summary / thinking 中点明假设，样例覆盖主要解读之一。

三类样例的判定边界（必须严格区分，禁止混淆）
审图时，一条规则对某个对象通常有三种结果：
1. 通过（pass）：规则适用于该对象，且对象满足规则要求。
2. 不通过（fail）：规则适用于该对象，但对象不满足规则要求。
3. 跳过/不适用（skip）：规则本身不适用于该对象——对象不在规则的适用范围内，因此既不算通过也不算不通过。

关键区分：
- 「适用前提 / 限定对象」不满足 → 应归入 skip_examples，不要写成 fail。
- 对象已落入适用范围，但「必须满足的约束」被违反 → 归入 fail_examples，不要写成 skip。
- 口语里的「只能是…」「必须是…」「禁止…」通常表示：不符合该要求时是不通过，而不是跳过。
- 口语里的「…中的…」「对…而言」「当…时」「若为…则…」通常表示：只对某类对象生效；其它类对象应跳过。

对比示例（务必按此精神理解规则，不要照抄焊缝场景）：
A. 「焊缝中的双面焊缝，高度大于 5」
   - 含义：只检查双面焊缝；高度须 > 5。
   - 双面焊缝且高度 6 → pass
   - 双面焊缝且高度 4 → fail（已适用，但高度不满足）
   - 单面焊缝（任意高度）→ skip（不是本规则的检查对象，不适用）

B. 「焊缝只能是双面焊缝，并且高度大于 5」
   - 含义：所有焊缝都必须是双面，且高度 > 5；「只能是双面」是强制要求，不是适用前提。
   - 双面焊缝且高度 6 → pass
   - 双面焊缝且高度 4 → fail
   - 单面焊缝 → fail（违反了「只能是双面」，不是跳过）

生成要求：
- 先拆出「适用谁」与「适用后要满足什么」；再分别构造 pass / fail / skip。
- 若规则没有额外适用前提（对所选区域内对象一律适用），skip_examples 可给边界外/无关对象 1～2 条，并在 label 中标明「不适用」；不要把真正的违规写成 skip。
- fail 样例应尽量贴近边界；skip 样例应清楚体现「为何不适用」。
- 样例紧扣当前规则；不要套用无关通用例子。

输出 JSON schema：
{
  "thinking": ["步骤1", "步骤2"],
  "pass_examples": [{"label": "简短标签", "sample": "具体通过场景描述"}],
  "fail_examples": [{"label": "简短标签", "sample": "具体不通过场景描述"}],
  "skip_examples": [{"label": "简短标签", "sample": "具体跳过/不适用场景描述"}],
  "suggestions": [],
  "summary": "一至两句中文总结"
}
"""


def build_smart_validate_user_prompt(
    *,
    text: str,
    review_area: str,
    area_label_zh: str,
    parse_context: Optional[Dict[str, Any]] = None,
    dimension_type_id: Optional[str] = None,
) -> str:
    parts = [
        f"用户所选审查区域：review_area={review_area}（{area_label_zh}）",
    ]
    preferred_dim = str(dimension_type_id or "").strip()
    if preferred_dim:
        parts.append(f"用户已选定目标类型：dimension_type_id={preferred_dim}")
    parts.extend(
        [
            "",
            "可选区域对照：",
            json.dumps(VALID_REVIEW_AREAS, ensure_ascii=False, indent=2),
            "",
            "用户输入：",
            text.strip(),
            "",
            "请解释该规则的判定边界，并生成通过/不通过/跳过样例。",
            "请特别区分：适用前提不满足→skip_examples；适用范围内约束被违反→fail_examples。",
            "不要做「是否像规则 / 区域是否一致」校验，也不要拒答。",
        ]
    )
    if parse_context:
        slim = {
            k: parse_context.get(k)
            for k in ("status", "reason", "condition", "textCondition", "missing")
            if parse_context.get(k) is not None
        }
        if slim:
            parts.extend(
                [
                    "",
                    "参考：系统对该规则的结构化解析结果（仅供理解参考；边界样例仍以用户输入为准）：",
                    json.dumps(slim, ensure_ascii=False, indent=2),
                ]
            )
    return "\n".join(parts)
