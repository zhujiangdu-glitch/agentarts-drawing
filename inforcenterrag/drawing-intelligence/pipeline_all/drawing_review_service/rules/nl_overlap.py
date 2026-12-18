"""规则包内重复 / 冲突检测（自然语言 + 结构化，统一走「NL 正文对 NL 正文」）。

[职责]
录入/保存规则前，与**同一规则包内**已有规则比对；供 ``/api/rules/check-nl-overlap``
与前端保存确认使用。

产品口径（与方案 A 对齐）
----------------------
- **比较对象**：规则级一段可比对正文
  - 自然语言：``audit_prompt``
  - 结构化：``conditions[0].natural_language``（当前产品一条规则仅一条条件）
- **重复**
  - 同名（去空白、大小写不敏感）——不限类别
  - 同作用域 + 正文归一化后字面全等 → 不调 LLM
  - 同作用域 + LLM ``same`` / ``overlap``
- **冲突**
  - 同作用域 + LLM ``conflict``
  - 语义关闭时回退：同作用域正文不同 → 弱冲突 ``scope_overlap``
- **不报**：``complement`` / ``unrelated``，或置信度低于阈值

比较宇宙：
- 仅同一 ``package_id``（含系统包「全部规则」：只比 ``package_id=all_rules`` 的规则）
- NL↔NL、结构化↔结构化、NL↔结构化 均参与（统一语义核）
- **启用与未启用均参与**；已删除跳过；编辑排除自身；drawing_formats 无交集则跳过
- 命中结果标注已启用 / 未启用，供弹窗展示
- 语义：同 scope 全量、按 ``nl_overlap.batch_size`` 分批、最后汇总
"""

from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from drawing_review_service.models.rule_model import (
    PROPERTY_ALL,
    RuleCategory,
    _infer_rule_category,
)
from drawing_review_service.models.package_membership import (
    parse_package_ids_from_dict,
    peer_in_scope,
    union_scope_package_ids,
)

ChatJsonFn = Callable[..., Dict[str, Any]]

# 文本区里「条件上带 property」时，按 item 粒度进 scope，便于与 NL 字段级规则对齐
_TEXT_AREAS_WITH_PROPERTY = frozenset({"title_block", "bom", "revisions"})


def normalize_rule_name(name: Any) -> str:
    return re.sub(r"\s+", " ", str(name or "").strip()).casefold()


def normalize_audit_prompt(text: Any) -> str:
    """正文归一：去首尾空白、压缩空白；不做近义改写。"""
    return re.sub(r"\s+", " ", str(text or "").strip())


def normalize_package_id(raw: Any) -> str:
    pid = str(raw or "").strip()
    return pid or "all_rules"


def _formats_set(raw: Any) -> Set[str]:
    if isinstance(raw, str) and raw.strip():
        return {raw.strip().upper()}
    if isinstance(raw, list):
        return {str(x).strip().upper() for x in raw if str(x).strip()}
    return {"PDF"}


def formats_overlap(a: Any, b: Any) -> bool:
    fa, fb = _formats_set(a), _formats_set(b)
    if not fa or not fb:
        return True
    return bool(fa & fb)


def _annotation_value(raw: Any) -> str:
    if isinstance(raw, dict):
        return str(raw.get("value") or "").strip()
    return ""


def _dimension_type_id(raw: Any) -> str:
    """dimensionType 可能是字符串 id，或 {id,label_zh} 对象。"""
    if isinstance(raw, dict):
        return str(raw.get("id") or raw.get("value") or "").strip()
    return str(raw or "").strip()


def _rule_as_dict(rule: Any) -> Dict[str, Any]:
    if isinstance(rule, dict):
        return rule
    if hasattr(rule, "to_dict"):
        return rule.to_dict()  # type: ignore[no-any-return]
    return {}


def _rule_category_of(data: Dict[str, Any]) -> str:
    try:
        cat = _infer_rule_category(data)
        return cat.value if hasattr(cat, "value") else str(cat)
    except Exception:
        raw = str(data.get("rule_category") or "").strip().lower()
        if raw == "structured":
            return RuleCategory.STRUCTURED.value
        return RuleCategory.NATURAL_LANGUAGE.value


def _is_structured(data: Dict[str, Any]) -> bool:
    return _rule_category_of(data) == RuleCategory.STRUCTURED.value


def _category_label_zh(data: Dict[str, Any]) -> str:
    return "结构化" if _is_structured(data) else "自然语言"


def _primary_condition(data: Dict[str, Any]) -> Dict[str, Any]:
    """取结构化主条件（产品约定：conditions 仅 1 条；兼容缺省）。"""
    conds = data.get("conditions")
    if conds is None and isinstance(data.get("payload"), dict):
        conds = (data.get("payload") or {}).get("conditions")
    if isinstance(conds, list) and conds and isinstance(conds[0], dict):
        return conds[0]
    return {}


def extract_comparable_prompt(data: Dict[str, Any]) -> str:
    """抽取规则级「可比对正文」（一律当作自然语言字符串）。

    - 自然语言 → ``audit_prompt`` / ``text``
    - 结构化 → ``conditions[0].natural_language``
    """
    if _is_structured(data):
        c0 = _primary_condition(data)
        return normalize_audit_prompt(c0.get("natural_language") or "")
    return normalize_audit_prompt(data.get("audit_prompt") or data.get("text") or "")


def _enrich_from_structured_condition(data: Dict[str, Any]) -> Dict[str, Any]:
    """从结构化主条件补齐 scope 字段，使与 NL 的 ``nl_scope_key`` 口径一致。

    例如：绘图区用 ``dimensionType`` / ``annotationType``；
    标题栏格式条件用 ``property`` 升为 item 粒度，便于与 NL 字段级规则互比。
    """
    if not _is_structured(data):
        return data
    out = dict(data)
    c0 = _primary_condition(out)
    if not c0:
        return out

    area_from_cond = str(c0.get("area") or "").strip()
    if area_from_cond and not str(out.get("review_area") or "").strip():
        out["review_area"] = area_from_cond

    dim_id = _dimension_type_id(c0.get("dimensionType"))
    if dim_id:
        out["review_area"] = "drawing_area"
        out["target_area_or_class"] = dim_id
        out["rule_type"] = "KNOWN_ANNOTATION"

    anno = c0.get("annotationType") or c0.get("annotation_type")
    if isinstance(anno, dict) and _annotation_value(anno):
        out["annotation_type"] = anno

    prop = str(c0.get("property") or "").strip()
    area = str(out.get("review_area") or "").strip()
    # 条件上带了具体字段 → 按 item 作用域，避免「整区结构化」与「字段级 NL」永远对不上
    if prop and prop != PROPERTY_ALL and area in _TEXT_AREAS_WITH_PROPERTY:
        out["text_audit_grain"] = "item"
        out["property"] = prop

    return out


def nl_scope_key(data: Dict[str, Any]) -> Tuple[str, ...]:
    """作用域指纹：区域 + 层级 + 字段/目标 + 子类型。

    结构化规则会先经 ``_enrich_from_structured_condition`` 对齐字段后再算指纹。
    """
    data = _enrich_from_structured_condition(dict(data or {}))
    review_area = str(data.get("review_area") or "").strip()
    target = str(data.get("target_area_or_class") or "").strip()
    if not review_area:
        review_area = target
    grain = str(data.get("text_audit_grain") or "area").strip().lower()
    if grain not in ("area", "item"):
        grain = "area"
    prop = str(data.get("property") or "").strip()
    if grain == "item" and review_area in _TEXT_AREAS_WITH_PROPERTY:
        if not prop or prop == PROPERTY_ALL:
            prop = PROPERTY_ALL
    else:
        prop = ""
    dim = ""
    anno = ""
    if review_area == "drawing_area" or str(data.get("rule_type") or "") == "KNOWN_ANNOTATION":
        dim = target
        anno = _annotation_value(data.get("annotation_type") or data.get("annotationType"))
        prop = ""
        grain = "area"
    return (review_area or target, grain, prop, dim, anno)


def scopes_compatible(a: Tuple[str, ...], b: Tuple[str, ...]) -> bool:
    """同作用域判定（含软匹配，避免 NL 整区/__all__ vs 结构化字段级永远比不上）。

    - 完全一致 → 兼容
    - 绘图区：同目标；一侧无 annotation 子类型时可与「同目标」比对；两侧都有且不同 → 不比
    - 文本区（标题栏/明细/变更）：同区域时
      - 整区(area) ↔ 字段(item) 可比
      - item/__all__（PROPERTY_ALL）视为通配，可与任意具体字段比对
      - item 且两侧都是具体字段且不同 → 不比
    """
    if a == b:
        return True
    area_a, grain_a, prop_a, dim_a, anno_a = a
    area_b, grain_b, prop_b, dim_b, anno_b = b

    def _prop_wildcard(prop: str) -> bool:
        p = str(prop or "").strip()
        return (not p) or p == PROPERTY_ALL

    # 绘图区：同目标 + 子类型软匹配
    if area_a == "drawing_area" and area_b == "drawing_area":
        if dim_a != dim_b or not dim_a:
            return False
        if not anno_a or not anno_b:
            return True
        return anno_a == anno_b

    # 文本区：同区域；grain/property 软匹配
    if area_a in _TEXT_AREAS_WITH_PROPERTY and area_a == area_b:
        if (grain_a, prop_a) == (grain_b, prop_b):
            return True
        a_area_level = grain_a == "area" and _prop_wildcard(prop_a)
        b_area_level = grain_b == "area" and _prop_wildcard(prop_b)
        a_item = grain_a == "item"
        b_item = grain_b == "item"

        # 整区 ↔ 字段
        if (a_area_level and b_item) or (b_area_level and a_item):
            return True

        # 两侧 item：同字段，或任一侧为 __all__ 通配
        if a_item and b_item:
            if prop_a == prop_b:
                return True
            if _prop_wildcard(prop_a) or _prop_wildcard(prop_b):
                return True
            return False

        return False

    return False


def _scope_label(key: Tuple[str, ...]) -> str:
    area, grain, prop, dim, anno = key
    parts = [area or "—"]
    if grain == "item":
        parts.append(f"item/{prop or PROPERTY_ALL}")
    if dim:
        parts.append(f"目标:{dim}")
    if anno:
        parts.append(f"子类型:{anno}")
    return " · ".join(parts)


def _scope_key_list(key: Tuple[str, ...]) -> List[str]:
    return [str(x or "") for x in key]


def _enabled_label(other: Dict[str, Any]) -> str:
    return "已启用" if bool(other.get("enabled", True)) else "未启用"


def _overlap_summary(kind: str, extra: Optional[Dict[str, Any]] = None) -> str:
    """供前端弹窗展示的简短判定说明（替代冗长 reason）。"""
    k = str(kind or "").strip()
    extra = extra or {}
    if k == "duplicate_name":
        return "规则名称相同"
    if k == "duplicate_prompt":
        return "同作用域正文完全相同"
    if k == "semantic_duplicate":
        return "同作用域语义高度相似"
    if k == "semantic_overlap":
        return "同作用域部分重叠（弱重复）"
    if k == "semantic_conflict":
        return "同作用域语义冲突"
    if k == "scope_overlap":
        if extra.get("llm_failed"):
            return "同作用域正文不同（语义判定失败，请人工核对）"
        return "同作用域正文不同（弱冲突）"
    return ""


def _hit(
    *,
    kind: str,
    severity: str,
    reason: str,
    other: Dict[str, Any],
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    enabled = bool(other.get("enabled", True))
    comparable = extract_comparable_prompt(other)
    other_scope_key = nl_scope_key(other)
    other_pkg_ids = parse_package_ids_from_dict(other)
    out: Dict[str, Any] = {
        "kind": kind,
        "severity": severity,
        "reason": reason,
        "summary": _overlap_summary(kind, extra),
        "comparable_prompt": comparable,
        "rule_id": str(other.get("rule_id") or ""),
        "name": str(other.get("name") or ""),
        "package_ids": other_pkg_ids,
        "package_id": normalize_package_id(other.get("package_id")),
        "review_area": str(other.get("review_area") or other.get("target_area_or_class") or ""),
        "scope_label": _scope_label(other_scope_key),
        "scope_key": _scope_key_list(other_scope_key),
        "enabled": enabled,
        "enabled_label": "已启用" if enabled else "未启用",
        "rule_category": _rule_category_of(other),
        "rule_category_label": _category_label_zh(other),
    }
    if extra:
        out.update(extra)
    return out


def _peer_display_name(other: Dict[str, Any]) -> str:
    name = str(other.get("name") or other.get("rule_id") or "").strip() or "（未命名）"
    return f"{name}（{_category_label_zh(other)}·{_enabled_label(other)}）"


def check_nl_rule_overlap(
    candidate: Dict[str, Any],
    existing_rules: Sequence[Any],
    *,
    exclude_rule_id: Optional[str] = None,
    enabled_only: bool = False,
    same_package_only: bool = True,
    skip_all_rules_package: bool = False,
    semantic_enabled: Optional[bool] = None,
    semantic_settings: Optional[Dict[str, Any]] = None,
    chat_json_fn: Optional[ChatJsonFn] = None,
) -> Dict[str, Any]:
    """比对候选规则与库中规则，返回 duplicates / conflicts。

    候选与库内均可为自然语言或结构化；语义层只比较「可比对正文」字符串。

    - 默认仅比对同一 package_id（跨包不限制；「全部规则」只比归属 all_rules 的规则）
    - 默认含未启用规则；命中带 enabled / enabled_label
    - ``skip_all_rules_package=True`` 时可跳过系统包（兼容旧行为，默认 False）
    - ``semantic_enabled``：True 时分批 LLM；False 时同 scope 正文不同 → 弱冲突
    """
    from drawing_review_service.rules.nl_overlap_semantic import (
        classify_nl_relations_batched,
        filter_reportable_relations,
        load_nl_overlap_semantic_settings,
    )

    cand = dict(candidate or {})
    exclude = str(exclude_rule_id or cand.get("rule_id") or "").strip()
    cand_pkg = normalize_package_id(cand.get("package_id"))
    cand_pkg_ids = union_scope_package_ids(
        cand.get("package_ids") if cand.get("package_ids") is not None else parse_package_ids_from_dict(cand)
    )
    cand_name = normalize_rule_name(cand.get("name"))
    # 统一抽正文：结构化走 conditions[0].natural_language
    cand_prompt = extract_comparable_prompt(cand)
    cand_scope = nl_scope_key(cand)
    cand_formats = cand.get("drawing_formats")
    scope_label = _scope_label(cand_scope)
    cand_cat_label = _category_label_zh(cand)

    settings = dict(load_nl_overlap_semantic_settings(semantic_settings or {}))
    if semantic_enabled is not None:
        settings["semantic_enabled"] = bool(semantic_enabled)
    use_semantic = bool(settings.get("semantic_enabled"))

    empty = {
        "ok": True,
        "has_duplicates": False,
        "has_conflicts": False,
        "duplicates": [],
        "conflicts": [],
        "package_id": cand_pkg,
        "skipped": False,
        "semantic": {
            "enabled": use_semantic,
            "ran": False,
            "batches": 0,
            "peer_count": 0,
            "errors": [],
        },
        "scope": {
            "key": list(cand_scope),
            "label": scope_label,
            "name_normalized": cand_name,
            "prompt_normalized": cand_prompt,
            "package_id": cand_pkg,
            "candidate_category": _rule_category_of(cand),
        },
        "note": (
            "在候选规则所属的全部规则包内检测（自然语言与结构化均参与；启用与未启用均参与）。"
        ),
        "package_ids": cand_pkg_ids,
    }
    if skip_all_rules_package and cand_pkg == "all_rules":
        empty["skipped"] = True
        empty["skip_reason"] = "当前为系统包「全部规则」，已按配置跳过重复/冲突检测"
        empty["note"] = empty["skip_reason"]
        return empty

    duplicates: List[Dict[str, Any]] = []
    conflicts: List[Dict[str, Any]] = []
    seen_dup: Set[Tuple[str, str]] = set()
    seen_conf: Set[Tuple[str, str]] = set()
    semantic_peers: List[Dict[str, Any]] = []
    peer_by_id: Dict[str, Dict[str, Any]] = {}

    for raw in existing_rules or []:
        other = _rule_as_dict(raw)
        oid = str(other.get("rule_id") or "").strip()
        if not oid or (exclude and oid == exclude):
            continue
        if hasattr(raw, "is_deleted") and callable(raw.is_deleted) and raw.is_deleted():
            continue
        if other.get("deleted") or other.get("is_deleted") is True:
            continue
        if enabled_only and not bool(other.get("enabled", True)):
            continue
        if same_package_only:
            other_pkg_ids = parse_package_ids_from_dict(other)
            if not peer_in_scope(other_pkg_ids, cand_pkg_ids):
                continue
        if not formats_overlap(cand_formats, other.get("drawing_formats")):
            continue

        other_name = normalize_rule_name(other.get("name"))
        if cand_name and other_name and cand_name == other_name:
            key = ("name", oid)
            if key not in seen_dup:
                seen_dup.add(key)
                duplicates.append(
                    _hit(
                        kind="duplicate_name",
                        severity="warn",
                        reason=(
                            f"本规则包内名称与已有{_category_label_zh(other)}规则"
                            f"（{_enabled_label(other)}）相同："
                            f"「{other.get('name') or oid}」"
                        ),
                        other=other,
                    )
                )

        # 无比对正文则无法做逻辑重复/冲突（仍可能已报同名）
        if not cand_prompt:
            continue

        other_scope = nl_scope_key(other)
        if not scopes_compatible(cand_scope, other_scope):
            continue
        other_prompt = extract_comparable_prompt(other)
        if not other_prompt:
            continue

        peer_name = _peer_display_name(other)

        if other_prompt == cand_prompt:
            key = ("prompt", oid)
            if key not in seen_dup:
                seen_dup.add(key)
                duplicates.append(
                    _hit(
                        kind="duplicate_prompt",
                        severity="warn",
                        reason=(
                            f"本规则包内同作用域（{scope_label}）判定逻辑与已有规则完全相同："
                            f"「{peer_name}」（候选为{cand_cat_label}）"
                        ),
                        other=other,
                        extra={"relation": "same", "confidence": 1.0},
                    )
                )
            continue

        if use_semantic:
            # 语义核只吃字符串；rule_id/name 供回填展示
            semantic_peers.append(
                {
                    "rule_id": oid,
                    "name": str(other.get("name") or ""),
                    "audit_prompt": other_prompt,
                }
            )
            peer_by_id[oid] = other
        else:
            key = ("scope", oid)
            if key not in seen_conf:
                seen_conf.add(key)
                conflicts.append(
                    _hit(
                        kind="scope_overlap",
                        severity="warn",
                        reason=(
                            f"本规则包内同作用域（{scope_label}）已有其它规则 "
                            f"「{peer_name}」，正文不同，可能互相覆盖或结论不一致，请人工核对"
                        ),
                        other=other,
                    )
                )

    semantic_meta = {
        "enabled": use_semantic,
        "ran": False,
        "batches": 0,
        "peer_count": len(semantic_peers),
        "errors": [],
        "confidence_min": float(settings.get("confidence_min") or 0.75),
        "batch_size": int(settings.get("batch_size") or 8),
    }

    if use_semantic and semantic_peers and cand_prompt:
        classified = classify_nl_relations_batched(
            candidate_prompt=cand_prompt,
            scope_label=scope_label,
            peers=semantic_peers,
            batch_size=int(settings.get("batch_size") or 8),
            chat_json_fn=chat_json_fn,
        )
        semantic_meta["ran"] = True
        semantic_meta["batches"] = int(classified.get("batches") or 0)
        semantic_meta["errors"] = list(classified.get("errors") or [])
        reportable = filter_reportable_relations(
            classified.get("items") or [],
            confidence_min=float(settings.get("confidence_min") or 0.75),
        )
        reported_ids: Set[str] = set()
        for item in reportable:
            oid = str(item.get("rule_id") or "").strip()
            other = peer_by_id.get(oid)
            if not other:
                continue
            rel = str(item.get("relation") or "").strip().lower()
            conf = float(item.get("confidence") or 0.0)
            reason_zh = str(item.get("reason_zh") or "").strip()
            peer_name = _peer_display_name(other)
            extra = {"relation": rel, "confidence": conf, "reason_zh": reason_zh}

            if rel == "same":
                key = ("semantic_same", oid)
                if key in seen_dup:
                    continue
                seen_dup.add(key)
                reported_ids.add(oid)
                duplicates.append(
                    _hit(
                        kind="semantic_duplicate",
                        severity="warn",
                        reason=(
                            f"本规则包内同作用域（{scope_label}）与「{peer_name}」语义重复"
                            + (f"：{reason_zh}" if reason_zh else "")
                        ),
                        other=other,
                        extra=extra,
                    )
                )
            elif rel == "overlap":
                key = ("semantic_overlap", oid)
                if key in seen_dup:
                    continue
                seen_dup.add(key)
                reported_ids.add(oid)
                duplicates.append(
                    _hit(
                        kind="semantic_overlap",
                        severity="info",
                        reason=(
                            f"本规则包内同作用域（{scope_label}）与「{peer_name}」部分重叠（弱重复，非冲突）"
                            + (f"：{reason_zh}" if reason_zh else "")
                        ),
                        other=other,
                        extra=extra,
                    )
                )
            elif rel == "conflict":
                key = ("semantic_conflict", oid)
                if key in seen_conf:
                    continue
                seen_conf.add(key)
                reported_ids.add(oid)
                conflicts.append(
                    _hit(
                        kind="semantic_conflict",
                        severity="warn",
                        reason=(
                            f"本规则包内同作用域（{scope_label}）与「{peer_name}」语义冲突"
                            + (f"：{reason_zh}" if reason_zh else "")
                        ),
                        other=other,
                        extra=extra,
                    )
                )

        # LLM 批次失败时回退弱冲突，避免「检测跑了但用户毫无感知」
        for item in classified.get("items") or []:
            if not isinstance(item, dict) or not item.get("llm_failed"):
                continue
            oid = str(item.get("rule_id") or "").strip()
            if not oid or oid in reported_ids:
                continue
            other = peer_by_id.get(oid)
            if not other:
                continue
            key = ("scope", oid)
            if key in seen_conf:
                continue
            seen_conf.add(key)
            peer_name = _peer_display_name(other)
            conflicts.append(
                _hit(
                    kind="scope_overlap",
                    severity="warn",
                    reason=(
                        f"本规则包内同作用域（{scope_label}）已有其它规则「{peer_name}」，"
                        f"正文不同；语义判定暂时失败，请人工核对是否重复/冲突"
                    ),
                    other=other,
                    extra={"llm_failed": True},
                )
            )

    note = (
        "仅在同一规则包内检测（自然语言与结构化统一按判定逻辑正文比对）："
        "重复=同名、同作用域同正文，或语义 same/overlap；"
        "冲突=语义 conflict"
        + ("（语义关闭时回退为同作用域正文不同的弱冲突）。" if not use_semantic else "。")
        + "跨规则包与「全部规则」包不做限制；不拦截保存，仅提示。"
    )
    if semantic_meta.get("errors"):
        note += " 部分语义批次调用失败，已跳过对应条目。"

    return {
        "ok": True,
        "has_duplicates": bool(duplicates),
        "has_conflicts": bool(conflicts),
        "duplicates": duplicates,
        "conflicts": conflicts,
        "package_id": cand_pkg,
        "skipped": False,
        "semantic": semantic_meta,
        "scope": {
            "key": list(cand_scope),
            "label": scope_label,
            "name_normalized": cand_name,
            "prompt_normalized": cand_prompt,
            "package_id": cand_pkg,
            "candidate_category": _rule_category_of(cand),
        },
        "note": note,
    }
