"""审核报告导出用的中文展示标签。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, Optional

from drawing_review_service.models.annotation_targets import annotation_target_label
from drawing_review_service.models.schemas import TEXT_AREA_LABELS, TEXT_AREA_TARGETS, RuleDefinition, RuleType

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
DEFAULT_DRAWING_SCHEMA_PATH = (
    _PIPELINE_ALL / "audit_engine_service" / "config" / "drawing_audit_parameter_schema.yaml"
)
DEFAULT_TEXT_SCHEMA_PATH = (
    _PIPELINE_ALL / "audit_engine_service" / "config" / "text_audit_parameter_schema.yaml"
)

AUDIT_STATUS_LABELS = {
    "PASS": "通过",
    "FAIL": "失败",
    "SKIP": "跳过",
}

RULE_TYPE_LABELS = {
    RuleType.TEXT_AREA.value: "文本",
    RuleType.KNOWN_ANNOTATION.value: "标注信息",
}

_ROW_REF_RE = re.compile(r"^(row:\d+)\s+(.+)$")
_ROW_ZH_RE = re.compile(r"^(第\s*\d+\s*行)\s+(.+)$")


def audit_status_display(status: str) -> str:
    key = str(status or "").strip().upper()
    if not key:
        return ""
    return AUDIT_STATUS_LABELS.get(key, status)


def rule_type_display(rule_type: str) -> str:
    key = str(rule_type or "").strip()
    if not key:
        return ""
    return RULE_TYPE_LABELS.get(key, key)


def _load_yaml(path: Path) -> Dict[str, Any]:
    if yaml is None:
        return {}
    if not path.is_file():
        return {}
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return data if isinstance(data, dict) else {}


def _index_drawing_parameters(doc: Dict[str, Any], index: Dict[str, str]) -> None:
    for dt in doc.get("dimension_types") or []:
        if not isinstance(dt, dict):
            continue
        dt_id = str(dt.get("id") or "").strip()
        label_zh = str(dt.get("label_zh") or "").strip()
        if dt_id and label_zh:
            index.setdefault(dt_id, label_zh)
        for param in dt.get("parameters") or []:
            if not isinstance(param, dict):
                continue
            pid = str(param.get("id") or "").strip()
            plabel = str(param.get("label_zh") or "").strip()
            if pid and plabel:
                index[pid] = plabel
            for child in param.get("children") or []:
                if not isinstance(child, dict):
                    continue
                cid = str(child.get("id") or "").strip()
                clabel = str(child.get("label_zh") or "").strip()
                if cid and clabel:
                    index[cid] = clabel


def _index_text_format_attributes(doc: Dict[str, Any], index: Dict[str, str]) -> None:
    re_cfg = doc.get("rule_editor") or {}
    for group in re_cfg.get("format_attributes") or []:
        if not isinstance(group, dict):
            continue
        for item in group.get("items") or []:
            if not isinstance(item, dict):
                continue
            iid = str(item.get("id") or "").strip()
            label = str(item.get("label_zh") or "").strip()
            if iid and label:
                index[iid] = label
    for area in re_cfg.get("existence_targets") or []:
        if not isinstance(area, dict):
            continue
        aid = str(area.get("id") or "").strip()
        label = str(area.get("label_zh") or "").strip()
        if aid and label:
            index.setdefault(aid, label)


def build_audit_item_label_index(
    *,
    drawing_schema_path: Path | str | None = None,
    text_schema_path: Path | str | None = None,
) -> Dict[str, str]:
    """审核项 id → 中文名（绘图区参数 + 文本区格式属性 + 文本区域）。"""
    index: Dict[str, str] = dict(TEXT_AREA_LABELS)
    drawing_path = Path(drawing_schema_path).expanduser().resolve() if drawing_schema_path else DEFAULT_DRAWING_SCHEMA_PATH
    text_path = Path(text_schema_path).expanduser().resolve() if text_schema_path else DEFAULT_TEXT_SCHEMA_PATH
    _index_drawing_parameters(_load_yaml(drawing_path), index)
    _index_text_format_attributes(_load_yaml(text_path), index)
    return index


def _translate_audit_item_id(item_id: str, label_index: Dict[str, str]) -> str:
    key = str(item_id or "").strip()
    if not key:
        return ""
    if key.startswith("fit_property."):
        try:
            from audit_engine_service.audit.fit_tolerance_index import fit_property_label

            return fit_property_label(key.split(".", 1)[1])
        except ImportError:
            pass
    if key.startswith("fit_basis_system."):
        try:
            from audit_engine_service.audit.fit_tolerance_index import basis_system_label

            return basis_system_label(key.split(".", 1)[1])
        except ImportError:
            pass
    if key == "fit_preferred":
        return "国标优选配合"
    return label_index.get(key, key)


def field_name_display(field_name: str, label_index: Optional[Dict[str, str]] = None) -> str:
    """字段/区域列：中文原样；英文 audit_item_id 查表；保留 row:N / 第 N 行 前缀。"""
    text = str(field_name or "").strip()
    if not text:
        return ""
    index = label_index if label_index is not None else build_audit_item_label_index()

    match = _ROW_REF_RE.match(text)
    if match:
        return f"{match.group(1)} {_translate_audit_item_id(match.group(2), index)}"
    match = _ROW_ZH_RE.match(text)
    if match:
        return f"{match.group(1)} {_translate_audit_item_id(match.group(2), index)}"
    return _translate_audit_item_id(text, index)


def result_target_display(
    target: str,
    *,
    rule_type: str = "",
    rule: Optional[RuleDefinition] = None,
    label_index: Optional[Dict[str, str]] = None,
) -> str:
    """审核目标列：优先规则定义，否则按 target id 映射。"""
    if rule is not None and hasattr(rule, "to_dict"):
        d = rule.to_dict()
        target = str(d.get("target_area_or_class") or d.get("review_area") or target or "")
        rule_type = str(d.get("rule_type") or rule_type or "")
    elif rule is not None:
        target = str(getattr(rule, "target_area_or_class", None) or target or "")
        rt = getattr(rule, "rule_type", None)
        rule_type = str(rt.value if hasattr(rt, "value") else rt or rule_type or "")

    raw = str(target or "").strip()
    if not raw:
        return ""

    index = label_index if label_index is not None else build_audit_item_label_index()
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    labels: list[str] = []
    for part in parts:
        if part in index:
            labels.append(index[part])
        elif rule_type == "TEXT_AREA" or part in TEXT_AREA_TARGETS:
            labels.append(TEXT_AREA_LABELS.get(part, part))
        else:
            mapped = annotation_target_label(part)
            labels.append(mapped if mapped and mapped != part else index.get(part, mapped or part))
    return "、".join(labels)


class ExportLabelContext:
    """导出时复用的标签上下文（懒加载 schema 索引）。"""

    def __init__(self, registry: Any = None) -> None:
        self.registry = registry
        self._audit_item_labels: Optional[Dict[str, str]] = None

    @property
    def audit_item_labels(self) -> Dict[str, str]:
        if self._audit_item_labels is None:
            self._audit_item_labels = build_audit_item_label_index()
        return self._audit_item_labels

    def get_rule(self, rule_id: str) -> Optional[RuleDefinition]:
        if not self.registry or not rule_id:
            return None
        return self.registry.get_rule(rule_id)

    def rule_type(self, rule_type: str) -> str:
        return rule_type_display(rule_type)

    def target(self, result: Dict[str, Any]) -> str:
        rule_id = str(result.get("rule_id") or "")
        rule = self.get_rule(rule_id)
        return result_target_display(
            str(result.get("target") or ""),
            rule_type=str(result.get("rule_type") or ""),
            rule=rule,
            label_index=self.audit_item_labels,
        )

    def field_name(self, field_name: str) -> str:
        return field_name_display(field_name, self.audit_item_labels)

    def audit_status(self, status: str) -> str:
        return audit_status_display(status)
