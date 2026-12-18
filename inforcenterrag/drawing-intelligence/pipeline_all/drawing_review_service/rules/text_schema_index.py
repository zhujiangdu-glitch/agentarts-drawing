# -*- coding: utf-8 -*-
"""从 text_audit_parameter_schema.yaml 构建文本区规则编辑器配置。"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, Optional

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore

ROOT = Path(__file__).resolve().parent.parent
# 权威源在 audit-engine；gateway 仅只读加载，不再维护第二份 YAML
_PIPELINE_ALL = Path(__file__).resolve().parents[2]
DEFAULT_TEXT_SCHEMA_PATH = (
    _PIPELINE_ALL / "audit_engine_service" / "config" / "text_audit_parameter_schema.yaml"
)


def _load_yaml(path: Path) -> Dict[str, Any]:
    if yaml is None:
        raise RuntimeError("PyYAML 未安装，无法加载 text_audit_parameter_schema.yaml")
    if not path.is_file():
        raise FileNotFoundError(f"配置文件不存在: {path}")
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


class TextAuditSchemaIndex:
    """文本区审核 schema 索引（规则编辑器视图 + 字段库引用）。"""

    def __init__(self, doc: Dict[str, Any]) -> None:
        self.doc = doc
        self.version = str((doc.get("meta") or {}).get("version") or "").strip()

    @classmethod
    def load(cls, schema_path: Optional[Path | str] = None) -> "TextAuditSchemaIndex":
        path = Path(schema_path).expanduser().resolve() if schema_path else DEFAULT_TEXT_SCHEMA_PATH
        return cls(_load_yaml(path))

    def rule_editor_config(self) -> Dict[str, Any]:
        """转为规则编辑器前端使用的 camelCase JSON 结构。"""
        meta = deepcopy(self.doc.get("meta") or {})
        re_cfg = self.doc.get("rule_editor") or {}
        field_library = deepcopy(self.doc.get("field_library") or {})
        font_library = deepcopy(self.doc.get("font_library") or {})
        color_library = deepcopy(self.doc.get("color_library") or {})
        return {
            "meta": meta,
            "version": self.version,
            "fieldLibrary": field_library,
            "fontLibrary": font_library,
            "colorLibrary": color_library,
            "ruleEditor": {
                "areas": deepcopy(re_cfg.get("areas") or []),
                "ruleCategories": deepcopy(re_cfg.get("rule_categories") or []),
                "existenceTargets": deepcopy(re_cfg.get("existence_targets") or []),
                "contentOperators": deepcopy(re_cfg.get("content_operators") or []),
                "formatOperatorSets": deepcopy(re_cfg.get("format_operator_sets") or {}),
                "formatAttributes": deepcopy(re_cfg.get("format_attributes") or []),
                "segmentTemplate": deepcopy(re_cfg.get("segment_template") or {}),
            },
        }


_text_index: Optional[TextAuditSchemaIndex] = None


def get_text_audit_schema_index(
    schema_path: Optional[Path | str] = None,
    *,
    reload: bool = False,
) -> TextAuditSchemaIndex:
    global _text_index
    if _text_index is None or reload:
        _text_index = TextAuditSchemaIndex.load(schema_path)
    return _text_index
