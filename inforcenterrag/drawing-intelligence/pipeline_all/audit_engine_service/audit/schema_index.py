# -*- coding: utf-8 -*-
"""从 drawing_audit_parameter_schema.yaml 构建审核映射索引与规则编辑器配置。"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SCHEMA_PATH = ROOT / "config" / "drawing_audit_parameter_schema.yaml"

MappingKey = Tuple[str, str]


@dataclass(frozen=True)
class AuditFieldMapping:
    """审核参数字段 → 存储层字段的映射定义。"""

    type_id: str
    audit_id: str
    canonical_field: str
    when: Dict[str, Any] = field(default_factory=dict)
    audit_context: Optional[Dict[str, str]] = None
    segment_type: Optional[str] = None
    segment_field: Optional[str] = None


def _load_yaml(path: Path) -> Dict[str, Any]:
    if yaml is None:
        raise RuntimeError("PyYAML 未安装，无法加载 drawing_audit_parameter_schema.yaml")
    if not path.is_file():
        raise FileNotFoundError(f"配置文件不存在: {path}")
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _walk_audit_fields(
    params: List[Dict[str, Any]],
    *,
    type_id: str,
    context: Optional[Dict[str, str]] = None,
    mappings: Dict[MappingKey, List[AuditFieldMapping]],
) -> None:
    ctx = context or {}
    for item in params or []:
        kind = str(item.get("kind") or "")
        if kind == "enum_value":
            parent = str(item.get("parentField") or "")
            value = str(item.get("value") or "")
            child_ctx = dict(ctx)
            if parent and value:
                child_ctx[parent] = value
            _walk_audit_fields(
                item.get("children") or [],
                type_id=type_id,
                context=child_ctx,
                mappings=mappings,
            )
            continue

        if kind != "field":
            if item.get("children"):
                _walk_audit_fields(
                    item.get("children") or [],
                    type_id=type_id,
                    context=ctx,
                    mappings=mappings,
                )
            continue

        audit_id = str(item.get("id") or "")
        if not audit_id:
            continue

        maps_to = item.get("maps_to") if isinstance(item.get("maps_to"), dict) else {}
        canonical = str(maps_to.get("field") or audit_id)
        segment_type = str(maps_to.get("segment") or "").strip() or None
        segment_field = (
            str(maps_to.get("field") or "").strip() or None
            if segment_type
            else None
        )
        if segment_type:
            canonical = f"segments.{segment_type}.{segment_field or canonical}"
        when_raw = maps_to.get("when") or {}
        when = dict(when_raw) if isinstance(when_raw, dict) else {}
        audit_context = dict(ctx) if ctx else None

        key = (type_id, audit_id)
        mappings.setdefault(key, []).append(
            AuditFieldMapping(
                type_id=type_id,
                audit_id=audit_id,
                canonical_field=canonical,
                when=when,
                audit_context=audit_context,
                segment_type=segment_type,
                segment_field=segment_field,
            )
        )

        if item.get("children"):
            _walk_audit_fields(
                item.get("children") or [],
                type_id=type_id,
                context=ctx,
                mappings=mappings,
            )


class AuditSchemaIndex:
    """审核 schema 索引（maps_to / when + 规则编辑器视图）。"""

    def __init__(self, doc: Dict[str, Any]) -> None:
        self.doc = doc
        self.version = str((doc.get("meta") or {}).get("version") or "").strip()
        self.mappings: Dict[MappingKey, List[AuditFieldMapping]] = {}
        for dt in doc.get("dimension_types") or []:
            type_id = str(dt.get("id") or "")
            if not type_id:
                continue
            _walk_audit_fields(
                dt.get("parameters") or [],
                type_id=type_id,
                mappings=self.mappings,
            )

    @classmethod
    def load(cls, schema_path: Optional[Path | str] = None) -> "AuditSchemaIndex":
        path = Path(schema_path).expanduser().resolve() if schema_path else DEFAULT_SCHEMA_PATH
        return cls(_load_yaml(path))

    def mappings_for(self, type_id: str, audit_id: str) -> List[AuditFieldMapping]:
        return list(self.mappings.get((type_id, audit_id), []))

    def rule_editor_config(self) -> Dict[str, Any]:
        """转为规则编辑器前端使用的 camelCase JSON 结构。"""
        meta = deepcopy(self.doc.get("meta") or {})
        re_cfg = self.doc.get("rule_editor") or {}
        dimension_types: List[Dict[str, Any]] = []
        for dt in self.doc.get("dimension_types") or []:
            dimension_types.append(
                {
                    "id": dt.get("id"),
                    "label_zh": dt.get("label_zh"),
                    "label_en": dt.get("label_en"),
                    "rule_editor_supported": dt.get("rule_editor_supported", True),
                    "rule_editor_note": dt.get("rule_editor_note"),
                    "parameters": deepcopy(dt.get("parameters") or []),
                }
            )
        return {
            "meta": meta,
            "ruleEditor": {
                "parameterKinds": deepcopy(re_cfg.get("parameterKinds") or {}),
                "parameterLevels": deepcopy(re_cfg.get("parameterLevels") or {}),
                "areas": deepcopy(re_cfg.get("areas") or []),
                "operators": deepcopy(re_cfg.get("operators") or []),
                "parameterTypes": deepcopy(re_cfg.get("parameterTypes") or {}),
            },
            "dimensionTypes": dimension_types,
        }


_index: Optional[AuditSchemaIndex] = None


def get_audit_schema_index(
    schema_path: Optional[Path | str] = None,
    *,
    reload: bool = False,
) -> AuditSchemaIndex:
    global _index
    if _index is None or reload:
        _index = AuditSchemaIndex.load(schema_path)
    return _index
