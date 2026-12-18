"""文本规则审核层级（area / item）与空块适用性。

[SHARED] 评测台「期望适用」与 audit-model 空块 SKIP 共用，避免口径漂移。

纯代码约定（不调模型、不看规则名启发式）：
- ``area``：整区审核；目标块为空仍送审（缺块由模型判 FAIL，用于「必须有明细栏」等）
- ``item``：按条目轮询；目标块为空 → 代码直接 SKIP（用于「明细重量两位」等字段检查）

可选 item 的文本区：title_block / bom / revisions / additional_block。
标题栏 item 另可用 ``property``（``__all__``=全部 KV / 具体 label）限定受审字段。
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Optional, Union

RuleLike = Union[Mapping[str, Any], Any]

# 与结构化 conditions[].property / 字段库「全部属性」一致
PROPERTY_ALL = "__all__"

# 自然语言规则可配置 text_audit_grain=item 的审查区域
TEXT_ITEM_GRAIN_AREAS = frozenset(
    {"title_block", "bom", "revisions", "additional_block"}
)

_TARGET_ALIASES = {
    "title": "title_block",
    "tech": "technical_requirements",
    "technical": "technical_requirements",
    "明细": "bom",
    "明细栏": "bom",
    "标题栏": "title_block",
    "变更栏": "revisions",
    "技术要求": "technical_requirements",
    "附加栏": "additional_block",
    "additional": "additional_block",
    "peripheral": "additional_block",
}


def normalize_text_area_target(raw: Any) -> str:
    """规则 target → 文本区标准键。"""
    target = str(raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    return _TARGET_ALIASES.get(target, target)


def _rule_get(rule: RuleLike, key: str, default: Any = None) -> Any:
    if isinstance(rule, Mapping):
        return rule.get(key, default)
    return getattr(rule, key, default)


def text_rule_audit_grain(rule: RuleLike) -> str:
    """返回规范化审核层级：``area`` | ``item``。"""
    grain = str(_rule_get(rule, "text_audit_grain") or "area").strip().lower()
    return "item" if grain == "item" else "area"


def text_rule_property(rule: RuleLike) -> str:
    """KV 区 item 审核字段：``__all__`` 或具体 label；非标题栏/附加栏 item 返回空。"""
    prop = str(_rule_get(rule, "property") or "").strip()
    target = normalize_text_area_target(
        _rule_get(rule, "review_area")
        or _rule_get(rule, "target_area_or_class")
        or _rule_get(rule, "target")
        or ""
    )
    if text_rule_audit_grain(rule) != "item" or target not in (
        "title_block",
        "additional_block",
    ):
        return ""
    if not prop or prop == PROPERTY_ALL:
        return PROPERTY_ALL
    # 兼容误存「区域 - 字段名」
    if " - " in prop:
        left, right = prop.split(" - ", 1)
        if left.strip() in ("title_block", "additional_block", "标题栏", "附加栏") and right.strip():
            prop = right.strip()
    return prop

def normalize_title_block_property(
    raw: Any,
    *,
    grain: str,
    target: str,
    allowed_fields: Optional[Iterable[str]] = None,
) -> str:
    """标题栏/附加栏 item 审核字段白名单：未知字段回退 ``__all__``；其它区域返回空。"""
    g = str(grain or "area").strip().lower()
    area = normalize_text_area_target(target)
    if g != "item" or area not in ("title_block", "additional_block"):
        return ""
    prop = str(raw or "").strip()
    if not prop or prop == PROPERTY_ALL:
        return PROPERTY_ALL
    if " - " in prop:
        left, right = prop.split(" - ", 1)
        if left.strip() in ("title_block", "additional_block", "标题栏", "附加栏") and right.strip():
            prop = right.strip()
    if allowed_fields is not None:
        allowed = {str(f).strip() for f in allowed_fields if str(f).strip()}
        if not allowed or prop not in allowed:
            return PROPERTY_ALL
    return prop


def filter_title_block_rows_for_property(rows: Any, property_name: str) -> list:
    """按 property 筛标题栏/附加栏 KV 行；指定字段缺失时补一条 value=null 供必填类规则判 FAIL。"""
    items = list(rows) if isinstance(rows, list) else []
    prop = str(property_name or "").strip()
    if not prop or prop == PROPERTY_ALL:
        return items
    if " - " in prop:
        left, right = prop.split(" - ", 1)
        if left.strip() in ("title_block", "additional_block", "标题栏", "附加栏") and right.strip():
            prop = right.strip()
    matched = []
    for row in items:
        if not isinstance(row, dict):
            continue
        if str(row.get("label") or "").strip() == prop:
            matched.append(row)
    if matched:
        return matched
    # 有内容但缺该 label：合成空条目，避免「选了字段却因未抽出而整规则 SKIP」
    return [{"label": prop, "value": None, "_synthetic_missing": True}]


def text_rule_applicability_kind(rule: RuleLike) -> str:
    """兼容旧调用名：item→field（空块跳过），area→existence（空块仍审）。"""
    return "field" if text_rule_audit_grain(rule) == "item" else "existence"


def text_area_row_is_content(row: Any) -> bool:
    """是否为可参与 item 审核的内容行（排除仅表头占位与全空行）。"""
    if not isinstance(row, dict):
        return False
    if row.get("_header_only"):
        return False
    # 无业务列或全空 → 非内容
    cells = [
        v
        for k, v in row.items()
        if not str(k).startswith("_")
        and str(k)
        not in {
            "ocr_line_indices",
            "box_page_norm",
            "box_page",
            "box_crop",
            "box",
            "is_inferred",
            "confidence",
            "score",
        }
    ]
    if not cells:
        return False

    def _empty(v: Any) -> bool:
        if v is None:
            return True
        if isinstance(v, str):
            return not v.strip() or v.strip() in {"-", "—", "－", "/", "无", "null", "none", "n/a", "na"}
        return False

    return not all(_empty(v) for v in cells)


def text_area_content_rows(data: Any) -> list:
    """块内可供 item 轮询的内容行。"""
    if not isinstance(data, list):
        return []
    return [r for r in data if text_area_row_is_content(r)]


def text_area_data_is_empty(data: Any) -> bool:
    """结构化块是否视为「无内容」（供 item 空块 SKIP）。

    变更栏仅表头（``_header_only``）算「有区域、无内容」→ item 视为空并 SKIP。
    """
    if data is None:
        return True
    if isinstance(data, list):
        return len(text_area_content_rows(data)) == 0
    if isinstance(data, str):
        return not data.strip()
    if isinstance(data, dict):
        return len(data) == 0
    return False
