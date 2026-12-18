"""规则与规则包多对多归属工具。"""

from __future__ import annotations

from typing import Any, Iterable, List, Sequence, Set

ALL_RULES_PACKAGE = "all_rules"


def normalize_package_ids(raw: Any, *, legacy_single: Any = None) -> List[str]:
    """归一化为非空、去重的 package_id 列表。"""
    ids: List[str] = []
    seen: Set[str] = set()
    if isinstance(raw, list):
        for item in raw:
            pid = str(item or "").strip()
            if not pid or pid in seen:
                continue
            ids.append(pid)
            seen.add(pid)
    if not ids and legacy_single is not None:
        pid = str(legacy_single or "").strip() or ALL_RULES_PACKAGE
        ids = [pid]
    if not ids:
        ids = [ALL_RULES_PACKAGE]
    return ids


def parse_package_ids_from_dict(data: dict) -> List[str]:
    if not isinstance(data, dict):
        return [ALL_RULES_PACKAGE]
    if "package_ids" in data:
        return normalize_package_ids(data.get("package_ids"))
    return normalize_package_ids(None, legacy_single=data.get("package_id"))


def primary_package_id(package_ids: Sequence[str]) -> str:
    ids = normalize_package_ids(list(package_ids or []))
    for pid in ids:
        if pid != ALL_RULES_PACKAGE:
            return pid
    return ids[0] if ids else ALL_RULES_PACKAGE


def rule_belongs_to_package(package_ids: Sequence[str], package_id: str) -> bool:
    pkg = str(package_id or ALL_RULES_PACKAGE).strip() or ALL_RULES_PACKAGE
    ids = normalize_package_ids(list(package_ids or []))
    if pkg == ALL_RULES_PACKAGE:
        return True
    return pkg in ids


def union_scope_package_ids(package_ids: Sequence[str]) -> List[str]:
    """冲突/重复检测：候选规则所属的全部包。"""
    return normalize_package_ids(list(package_ids or []))


def peer_in_scope(other_package_ids: Sequence[str], scope_package_ids: Sequence[str]) -> bool:
    """库内规则是否与候选检测范围有包交集。"""
    scope = set(union_scope_package_ids(scope_package_ids))
    if ALL_RULES_PACKAGE in scope:
        other = normalize_package_ids(list(other_package_ids or []))
        return ALL_RULES_PACKAGE in other
    other = set(normalize_package_ids(list(other_package_ids or [])))
    return bool(scope & other)


def merge_package_ids(current: Sequence[str], add: Iterable[str], *, remove: Iterable[str] = ()) -> List[str]:
    cur = set(normalize_package_ids(list(current or [])))
    for pid in remove or []:
        cur.discard(str(pid or "").strip())
    for pid in add or []:
        p = str(pid or "").strip()
        if p:
            cur.add(p)
    if not cur:
        cur.add(ALL_RULES_PACKAGE)
    ordered = sorted(x for x in cur if x != ALL_RULES_PACKAGE)
    if ALL_RULES_PACKAGE in cur:
        ordered.append(ALL_RULES_PACKAGE)
    return ordered or [ALL_RULES_PACKAGE]
