# -*- coding: utf-8 -*-
"""从 dimension_parameter_schema.yaml 加载解析必填项（parse_requirements）。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SCHEMA_PATH = ROOT / "config" / "dimension_parameter_schema.yaml"


@dataclass(frozen=True)
class ParseRequirementRule:
    """条件化解析要求。"""

    when: Dict[str, Any] = field(default_factory=dict)
    all_of: tuple[str, ...] = ()
    any_of: tuple[str, ...] = ()


@dataclass(frozen=True)
class ParseRequirements:
    """单类型解析成功条件。"""

    all_of: tuple[str, ...] = ()
    any_of: tuple[str, ...] = ()
    base_all_of: tuple[str, ...] = ()
    require_array_min_length: Dict[str, int] = field(default_factory=dict)
    array_min_length: Dict[str, int] = field(default_factory=dict)
    text_match_any: tuple[str, ...] = ()
    rules: tuple[ParseRequirementRule, ...] = ()


def _load_yaml(path: Path) -> Dict[str, Any]:
    if yaml is None:
        raise RuntimeError("PyYAML 未安装，无法加载 dimension_parameter_schema.yaml")
    if not path.is_file():
        raise FileNotFoundError(f"配置文件不存在: {path}")
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _parse_requirements(raw: Any) -> ParseRequirements:
    if not isinstance(raw, dict):
        return ParseRequirements()

    rules: List[ParseRequirementRule] = []
    for item in raw.get("rules") or []:
        if not isinstance(item, dict):
            continue
        when = item.get("when") if isinstance(item.get("when"), dict) else {}
        rules.append(
            ParseRequirementRule(
                when=dict(when),
                all_of=tuple(str(x) for x in (item.get("all_of") or [])),
                any_of=tuple(str(x) for x in (item.get("any_of") or [])),
            )
        )

    array_min_length: Dict[str, int] = {}
    require_array_min_length: Dict[str, int] = {}
    for key, val in (raw.get("array_min_length") or {}).items():
        try:
            array_min_length[str(key)] = int(val)
        except (TypeError, ValueError):
            continue
    for key, val in (raw.get("require_array_min_length") or {}).items():
        try:
            require_array_min_length[str(key)] = int(val)
        except (TypeError, ValueError):
            continue

    return ParseRequirements(
        all_of=tuple(str(x) for x in (raw.get("all_of") or [])),
        any_of=tuple(str(x) for x in (raw.get("any_of") or [])),
        base_all_of=tuple(str(x) for x in (raw.get("base_all_of") or [])),
        require_array_min_length=require_array_min_length,
        array_min_length=array_min_length,
        text_match_any=tuple(str(x) for x in (raw.get("text_match_any") or [])),
        rules=tuple(rules),
    )


class ParameterSchemaIndex:
    """dimension_parameter_schema 运行时索引。"""

    def __init__(self, schema_path: Optional[Path | str] = None) -> None:
        path = Path(schema_path or DEFAULT_SCHEMA_PATH).expanduser().resolve()
        doc = _load_yaml(path)
        self.path = path
        self.version = str((doc.get("meta") or {}).get("version") or "")
        self._field_labels: Dict[str, Dict[str, str]] = {}
        self._requirements: Dict[str, ParseRequirements] = {}

        for item in doc.get("types") or []:
            if not isinstance(item, dict):
                continue
            type_id = str(item.get("type_id") or "").strip()
            if not type_id:
                continue
            self._requirements[type_id] = _parse_requirements(item.get("parse_requirements"))
            labels: Dict[str, str] = {}
            for fld in item.get("fields") or []:
                if isinstance(fld, dict) and fld.get("id"):
                    labels[str(fld["id"])] = str(fld.get("label_zh") or fld["id"])
            self._field_labels[type_id] = labels

    def parse_requirements(self, type_id: str) -> ParseRequirements:
        return self._requirements.get(type_id, ParseRequirements())

    def field_label(self, type_id: str, field_id: str) -> str:
        return self._field_labels.get(type_id, {}).get(field_id, field_id)


_index: Optional[ParameterSchemaIndex] = None


def get_parameter_schema_index(
    schema_path: Optional[Path | str] = None,
    *,
    reload: bool = False,
) -> ParameterSchemaIndex:
    global _index
    if _index is None or reload:
        _index = ParameterSchemaIndex(schema_path)
    return _index


def _when_matches(when: Mapping[str, Any], params: Mapping[str, Any]) -> bool:
    if not when:
        return True
    for key, expected in when.items():
        actual = params.get(key)
        if isinstance(expected, bool):
            if bool(actual) != expected:
                return False
        elif actual != expected:
            return False
    return True


def _is_present(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip() != ""
    if isinstance(value, (list, tuple, dict)):
        return len(value) > 0
    return True


def _missing_fields(
    field_ids: Sequence[str],
    params: Mapping[str, Any],
    *,
    type_id: str,
    index: ParameterSchemaIndex,
) -> List[str]:
    missing: List[str] = []
    for field_id in field_ids:
        if not _is_present(params.get(field_id)):
            label = index.field_label(type_id, field_id)
            missing.append(label)
    return missing


def _array_min_length_met(
    spec: Mapping[str, int],
    params: Mapping[str, Any],
    *,
    type_id: str,
    index: ParameterSchemaIndex,
) -> tuple[bool, List[str]]:
    if not spec:
        return False, []
    for field_id, min_len in spec.items():
        value = params.get(field_id)
        if isinstance(value, (list, tuple)) and len(value) >= min_len:
            return True, []
    labels = [index.field_label(type_id, fid) for fid in spec]
    return False, labels


def _text_match_met(patterns: Sequence[str], raw_text: str) -> bool:
    text = raw_text or ""
    for pattern in patterns:
        if not pattern:
            continue
        if re.search(pattern, text, re.IGNORECASE):
            return True
    return False


def evaluate_parse_requirements(
    type_id: str,
    *,
    business_params: Mapping[str, Any],
    base_params: Mapping[str, Any],
    raw_text: str = "",
    schema: Optional[ParameterSchemaIndex] = None,
) -> tuple[bool, List[str]]:
    """
    按 schema 判定解析是否成功。

    Returns
    -------
    (ok, errors)
    """
    index = schema or get_parameter_schema_index()
    reqs = index.parse_requirements(type_id)
    if not any(
        (
            reqs.all_of,
            reqs.any_of,
            reqs.base_all_of,
            reqs.require_array_min_length,
            reqs.array_min_length,
            reqs.text_match_any,
            reqs.rules,
        )
    ):
        return True, []

    merged = dict(base_params)
    merged.update(business_params)
    errors: List[str] = []

    missing_base = _missing_fields(reqs.base_all_of, merged, type_id=type_id, index=index)
    if missing_base:
        errors.extend(f"缺少 {name}" for name in missing_base)

    missing_all = _missing_fields(reqs.all_of, merged, type_id=type_id, index=index)
    if missing_all:
        errors.extend(f"缺少 {name}" for name in missing_all)

    if reqs.require_array_min_length:
        ok_req, _ = _array_min_length_met(
            reqs.require_array_min_length,
            merged,
            type_id=type_id,
            index=index,
        )
        if not ok_req:
            labels = [
                index.field_label(type_id, fid) for fid in reqs.require_array_min_length
            ]
            errors.append(f"缺少或未满足最小长度：{'、'.join(labels)}")

    if reqs.any_of or reqs.array_min_length:
        any_ok = (
            any(_is_present(merged.get(field_id)) for field_id in reqs.any_of)
            if reqs.any_of
            else False
        )
        arr_ok = False
        if reqs.array_min_length:
            arr_ok, _ = _array_min_length_met(
                reqs.array_min_length,
                merged,
                type_id=type_id,
                index=index,
            )
        if not any_ok and not arr_ok:
            labels = [index.field_label(type_id, fid) for fid in reqs.any_of]
            if reqs.array_min_length:
                labels.extend(
                    index.field_label(type_id, fid) for fid in reqs.array_min_length
                )
            errors.append(f"至少需要以下参数之一：{'、'.join(labels)}")

    if reqs.text_match_any and not _text_match_met(reqs.text_match_any, raw_text):
        errors.append("原文未匹配必需的文本标记")

    if reqs.rules:
        matched_rule: Optional[ParseRequirementRule] = None
        for rule in reqs.rules:
            if _when_matches(rule.when, merged):
                matched_rule = rule
                break
        if matched_rule is None:
            errors.append("未匹配到适用的解析条件分支")
        else:
            missing_rule_all = _missing_fields(
                matched_rule.all_of,
                merged,
                type_id=type_id,
                index=index,
            )
            if missing_rule_all:
                errors.extend(f"缺少 {name}" for name in missing_rule_all)
            if matched_rule.any_of and not any(
                _is_present(merged.get(field_id)) for field_id in matched_rule.any_of
            ):
                labels = [index.field_label(type_id, fid) for fid in matched_rule.any_of]
                errors.append(f"至少需要以下参数之一：{'、'.join(labels)}")

    return (len(errors) == 0, errors)
