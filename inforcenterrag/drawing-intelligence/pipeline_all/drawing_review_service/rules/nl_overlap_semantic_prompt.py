# -*- coding: utf-8 -*-
"""NL 规则同作用域语义关系判定提示词（方案 A）。

上游：nl_overlap_semantic.classify_nl_relations_batched
下游：结果映射为 duplicates / conflicts（same/overlap → 重复侧；conflict → 冲突侧）
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Sequence

NL_OVERLAP_SEMANTIC_SYSTEM_PROMPT = """你是二维工程图「自然语言审图规则」关系判定助手。
任务：判断「候选新规则」与同作用域下若干「已有规则」在审题上的关系。

只输出一个 JSON 对象，不要 markdown，不要解释性文字。

relation 只能取以下五选一（小写英文）：
- same：语义重复——表述不同但约束的是同一审题（等价或几乎等价）
- overlap：部分重叠——有交集但不是同一完整审题（一方更宽/更窄，或只覆盖对方一部分）；不算冲突
- complement：互补——同区域但审点不同，可同时存在（如「有没有某栏」vs「栏内某字段规则」）
- conflict：语义冲突——结论互斥（如小数位必须=1 vs 必须=2；必填 vs 允许空）
- unrelated：无关——几乎没有交集

判定要点：
1. 看「审什么 / 通过失败条件」，不要只看措辞是否相似。
2. 「存在性/完整性」与「字段内容/格式」通常是 complement，不要判成 conflict。
3. 同约束换说法（大写≈不能小写）判 same。
4. 一方是另一方的子集/加严，且不是互斥 → overlap，不是 conflict。
5. 仅当同时遵守会导致矛盾结论时才用 conflict。

输出格式：
{"items":[{"rule_id":"...","relation":"same|overlap|complement|conflict|unrelated","confidence":0.0-1.0,"reason_zh":"一句话中文理由"}]}

要求：
- items 必须覆盖用户给出的每一条已有规则（rule_id 原样回传），条数一致
- confidence 为 0～1 的小数
- reason_zh 简短中文，不超过 40 字
"""


def build_nl_overlap_semantic_user_prompt(
    *,
    candidate_prompt: str,
    scope_label: str,
    peers: Sequence[Dict[str, Any]],
) -> str:
    """构造一批同作用域已有规则的关系判定 user prompt。"""
    peer_rows: List[Dict[str, str]] = []
    for p in peers:
        peer_rows.append(
            {
                "rule_id": str(p.get("rule_id") or "").strip(),
                "name": str(p.get("name") or "").strip(),
                "audit_prompt": str(p.get("audit_prompt") or "").strip(),
            }
        )
    payload = {
        "scope": scope_label,
        "candidate": {"audit_prompt": str(candidate_prompt or "").strip()},
        "existing": peer_rows,
    }
    return (
        "请对下列候选规则与同作用域已有规则逐条判定 relation。\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
    )
