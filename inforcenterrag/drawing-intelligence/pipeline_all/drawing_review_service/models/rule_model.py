"""审图规则数据模型：父类 Rule + NaturalLanguageRule / StructuredRule。

落盘约定
--------
- 自然语言规则尽量保持 DI 既有扁平 JSON（去掉 batch_size / audit_conditions）。
- 缺 rule_category 时视为 natural_language。
- 审核层级沿用既有字段 text_audit_grain（area / item），不另造字段。
  文本区 item 可用于 title_block / bom / revisions / additional_block。
  标题栏/附加栏 item 另用顶层 property（__all__ / 具体 label），与结构化 conditions[].property 同形。
- review_area：文本区等于 target_area_or_class；标注规则为 drawing_area。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Union

from pipeline_shared.text_area import TEXT_AREA_TARGETS
from pipeline_shared.text_rule_applicability import TEXT_ITEM_GRAIN_AREAS

# 注意：仅依赖 schemas 中已先定义的枚举/工具，避免循环导入问题
from drawing_review_service.models.schemas import (  # noqa: WPS433
    FewShotExample,
    RuleType,
    Severity,
    utc_now_iso,
)
from drawing_review_service.models.package_membership import (  # noqa: WPS433
    normalize_package_ids,
    parse_package_ids_from_dict,
    primary_package_id,
)

REVIEW_AREA_DRAWING = "drawing_area"
TEXT_REVIEW_AREAS = frozenset(TEXT_AREA_TARGETS)
VALID_REVIEW_AREAS = TEXT_REVIEW_AREAS | {REVIEW_AREA_DRAWING}

# 与结构化 conditions[].property / 字段库「全部属性」一致
PROPERTY_ALL = "__all__"


def _normalize_nl_property(raw: Any, *, grain: str, target: str) -> str:
    """标题栏/附加栏 item：空/__all__ → __all__；其它区域清空。"""
    prop = str(raw or "").strip()
    area = str(target or "").strip()
    if grain == "item" and area in ("title_block", "additional_block"):
        if not prop or prop == PROPERTY_ALL:
            return PROPERTY_ALL
        # 兼容下拉展示文案误写入「区域 - 字段名」
        if " - " in prop:
            left, right = prop.split(" - ", 1)
            if left.strip() in ("title_block", "additional_block", "标题栏", "附加栏") and right.strip():
                prop = right.strip()
        return prop
    return ""

class RuleCategory(str, Enum):
    NATURAL_LANGUAGE = "natural_language"
    STRUCTURED = "structured"


def _normalize_formats(formats: Any) -> List[str]:
    if isinstance(formats, str) and formats.strip():
        return [formats.strip()]
    if not isinstance(formats, list) or not formats:
        return ["PDF"]
    return [str(x) for x in formats if str(x).strip()]


def _normalize_text_audit_grain(data: Dict[str, Any]) -> str:
    """只认既有字段 text_audit_grain；忽略误写入的 review_scope。"""
    raw = data.get("text_audit_grain")
    value = str(raw or "area").strip().lower()
    if value not in ("area", "item"):
        return "area"
    return value


def _infer_review_area(
    *,
    review_area: Any,
    rule_type: Optional[RuleType],
    target_area_or_class: str,
) -> str:
    ra = str(review_area or "").strip()
    if ra in VALID_REVIEW_AREAS:
        return ra
    if rule_type == RuleType.TEXT_AREA and target_area_or_class in TEXT_REVIEW_AREAS:
        return target_area_or_class
    if rule_type == RuleType.KNOWN_ANNOTATION:
        return REVIEW_AREA_DRAWING
    if target_area_or_class in TEXT_REVIEW_AREAS:
        return target_area_or_class
    return REVIEW_AREA_DRAWING if target_area_or_class else ""


def _infer_rule_category(data: Dict[str, Any]) -> RuleCategory:
    raw = str(data.get("rule_category") or "").strip()
    if raw == "editor":
        return RuleCategory.STRUCTURED
    if raw in (RuleCategory.NATURAL_LANGUAGE.value, RuleCategory.STRUCTURED.value):
        return RuleCategory(raw)
    if data.get("conditions") is not None or (data.get("payload") or {}).get("conditions") is not None:
        return RuleCategory.STRUCTURED
    return RuleCategory.NATURAL_LANGUAGE


def _few_shot_from_dict(fs: Any) -> Dict[str, List[FewShotExample]]:
    fs = fs or {}
    return {
        "reference": [FewShotExample.from_dict(x) for x in fs.get("reference") or []],
        "positive": [FewShotExample.from_dict(x) for x in fs.get("positive") or []],
        "negative": [FewShotExample.from_dict(x) for x in fs.get("negative") or []],
    }


def _few_shot_to_dict(fs: Dict[str, List[FewShotExample]]) -> Dict[str, List[Dict[str, str]]]:
    return {
        "reference": [x.to_dict() for x in fs.get("reference", [])],
        "positive": [x.to_dict() for x in fs.get("positive", [])],
        "negative": [x.to_dict() for x in fs.get("negative", [])],
    }


@dataclass
class Rule:
    """规则父类：身份与调度公共字段。"""

    rule_id: str
    name: str
    rule_category: RuleCategory = RuleCategory.NATURAL_LANGUAGE
    review_area: str = ""
    enabled: bool = True
    severity: Severity = Severity.WARNING
    version: int = 1
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = ""
    deleted_at: Optional[str] = None
    package_ids: List[str] = field(default_factory=lambda: ["all_rules"])
    drawing_formats: List[str] = field(default_factory=lambda: ["PDF"])
    rule_source: str = "industry_standard"
    modification_suggestion: str = ""
    # 审核层级（既有字段）：area=整区；item=按行/条目
    text_audit_grain: str = "area"
    provenance: Dict[str, Any] = field(default_factory=dict)

    def is_deleted(self) -> bool:
        return bool(str(self.deleted_at or "").strip())

    @property
    def package_id(self) -> str:
        return primary_package_id(self.package_ids)

    @package_id.setter
    def package_id(self, value: str) -> None:
        self.package_ids = normalize_package_ids(None, legacy_single=value)

    def base_dict(self) -> Dict[str, Any]:
        grain = str(self.text_audit_grain or "area").strip().lower()
        if grain not in ("area", "item"):
            grain = "area"
        d: Dict[str, Any] = {
            "rule_id": self.rule_id,
            "name": self.name,
            "rule_category": self.rule_category.value,
            "review_area": self.review_area,
            "text_audit_grain": grain,
            "enabled": self.enabled,
            "severity": self.severity.value if isinstance(self.severity, Severity) else str(self.severity),
            "version": self.version,
            "created_at": self.created_at,
            "package_ids": normalize_package_ids(self.package_ids),
            "package_id": primary_package_id(self.package_ids),
            "drawing_formats": list(self.drawing_formats or ["PDF"]),
            "rule_source": self.rule_source,
            "modification_suggestion": self.modification_suggestion,
        }
        if self.updated_at:
            d["updated_at"] = self.updated_at
        if self.deleted_at:
            d["deleted_at"] = self.deleted_at
        if self.provenance:
            d["provenance"] = self.provenance
        return d

    def validate_base(self) -> None:
        if self.rule_category not in (RuleCategory.NATURAL_LANGUAGE, RuleCategory.STRUCTURED):
            raise ValueError(f"无效 rule_category: {self.rule_category}")
        if self.review_area not in VALID_REVIEW_AREAS:
            raise ValueError(f"无效 review_area: {self.review_area}")
        grain = str(self.text_audit_grain or "area").strip().lower()
        if grain not in ("area", "item"):
            raise ValueError(f"无效 text_audit_grain: {self.text_audit_grain}")
        self.text_audit_grain = grain
        if grain == "item" and self.review_area not in (
            *TEXT_ITEM_GRAIN_AREAS,
            REVIEW_AREA_DRAWING,
        ):
            if self.review_area in TEXT_REVIEW_AREAS:
                raise ValueError(
                    "item 审核层级仅支持标题栏(title_block)、明细栏(bom)、变更栏(revisions)、附加栏(additional_block)或绘图区"
                )


@dataclass
class NaturalLanguageRule(Rule):
    """自然语言规则：模型审核。"""

    rule_type: RuleType = RuleType.TEXT_AREA
    target_area_or_class: str = ""
    audit_prompt: str = ""
    # 标题栏 item：受审 label-key（__all__=全部属性）；与结构化 conditions[].property 同形
    property: str = ""
    # 可选子类型（与结构化 conditions[].annotationType 同形：id/label_zh/value）
    annotation_type: Optional[Dict[str, Any]] = None
    few_shot_examples: Dict[str, List[FewShotExample]] = field(
        default_factory=lambda: {"reference": [], "positive": [], "negative": []}
    )

    def __post_init__(self) -> None:
        if not isinstance(self.rule_category, RuleCategory):
            self.rule_category = RuleCategory(str(self.rule_category))
        self.rule_category = RuleCategory.NATURAL_LANGUAGE
        if isinstance(self.rule_type, str):
            self.rule_type = RuleType(self.rule_type)
        if isinstance(self.severity, str):
            self.severity = Severity(self.severity)
        grain = str(self.text_audit_grain or "area").strip().lower()
        self.text_audit_grain = grain if grain in ("area", "item") else "area"
        if not self.review_area:
            self.review_area = _infer_review_area(
                review_area="",
                rule_type=self.rule_type,
                target_area_or_class=self.target_area_or_class,
            )
        self.property = _normalize_nl_property(
            self.property,
            grain=self.text_audit_grain,
            target=str(self.target_area_or_class or self.review_area or ""),
        )

    def to_dict(self) -> Dict[str, Any]:
        d = self.base_dict()
        d.update(
            {
                "rule_type": self.rule_type.value
                if isinstance(self.rule_type, RuleType)
                else str(self.rule_type),
                "target_area_or_class": self.target_area_or_class,
                "audit_prompt": self.audit_prompt,
                "few_shot_examples": _few_shot_to_dict(self.few_shot_examples),
            }
        )
        prop = _normalize_nl_property(
            self.property,
            grain=self.text_audit_grain,
            target=str(self.target_area_or_class or self.review_area or ""),
        )
        if prop:
            d["property"] = prop
        if self.annotation_type and isinstance(self.annotation_type, dict):
            value = str(self.annotation_type.get("value") or "").strip()
            if value:
                d["annotation_type"] = {
                    "id": str(self.annotation_type.get("id") or ""),
                    "label_zh": str(self.annotation_type.get("label_zh") or ""),
                    "value": value,
                    "parentField": str(self.annotation_type.get("parentField") or ""),
                }
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "NaturalLanguageRule":
        rule_type = RuleType(str(data.get("rule_type") or RuleType.TEXT_AREA.value))
        target = str(data.get("target_area_or_class") or "")
        review_area = _infer_review_area(
            review_area=data.get("review_area"),
            rule_type=rule_type,
            target_area_or_class=target,
        )
        created = str(data.get("created_at") or utc_now_iso())
        raw_anno = data.get("annotation_type") or data.get("annotationType")
        annotation_type: Optional[Dict[str, Any]] = None
        if isinstance(raw_anno, dict) and str(raw_anno.get("value") or "").strip():
            annotation_type = {
                "id": str(raw_anno.get("id") or ""),
                "label_zh": str(raw_anno.get("label_zh") or ""),
                "value": str(raw_anno.get("value") or "").strip(),
                "parentField": str(raw_anno.get("parentField") or ""),
            }
        grain = _normalize_text_audit_grain(data)
        return cls(
            rule_id=str(data.get("rule_id") or data.get("id") or ""),
            name=str(data.get("name") or data.get("rule_id") or ""),
            rule_category=RuleCategory.NATURAL_LANGUAGE,
            review_area=review_area,
            text_audit_grain=grain,
            enabled=bool(data.get("enabled", True)),
            severity=Severity(str(data.get("severity") or Severity.WARNING.value)),
            version=int(data.get("version") or 1),
            created_at=created,
            updated_at=str(data.get("updated_at") or ""),
            deleted_at=(str(data["deleted_at"]) if data.get("deleted_at") else None),
            package_ids=parse_package_ids_from_dict(data),
            drawing_formats=_normalize_formats(data.get("drawing_formats")),
            rule_source=str(data.get("rule_source") or "industry_standard"),
            modification_suggestion=str(data.get("modification_suggestion") or ""),
            provenance=dict(data.get("provenance") or {}),
            rule_type=rule_type,
            target_area_or_class=target,
            audit_prompt=str(data.get("audit_prompt") or (data.get("payload") or {}).get("audit_prompt") or ""),
            property=_normalize_nl_property(
                data.get("property"),
                grain=grain,
                target=target or review_area,
            ),
            annotation_type=annotation_type,
            few_shot_examples=_few_shot_from_dict(
                data.get("few_shot_examples") or (data.get("payload") or {}).get("few_shot_examples")
            ),
        )

    def validate(self) -> None:
        self.validate_base()
        if self.rule_type == RuleType.TEXT_AREA:
            if self.target_area_or_class not in TEXT_AREA_TARGETS:
                raise ValueError(f"无效文本区域: {self.target_area_or_class}")
            if self.text_audit_grain == "item" and self.target_area_or_class not in TEXT_ITEM_GRAIN_AREAS:
                raise ValueError(
                    "item 审核层级仅支持标题栏(title_block)、明细栏(bom)、变更栏(revisions)或附加栏(additional_block)"
                )
            self.review_area = self.target_area_or_class
            self.property = _normalize_nl_property(
                self.property,
                grain=self.text_audit_grain,
                target=self.target_area_or_class,
            )
        elif self.rule_type == RuleType.KNOWN_ANNOTATION:
            from drawing_review_service.models.annotation_targets import valid_annotation_target_ids

            if self.target_area_or_class not in valid_annotation_target_ids():
                raise ValueError(f"无效标注目标: {self.target_area_or_class}")
            self.review_area = REVIEW_AREA_DRAWING
            self.text_audit_grain = "area"
            self.property = ""
        else:
            raise ValueError(f"未知规则类型: {self.rule_type}")

    def effective_audit_prompt(self) -> str:
        return (self.audit_prompt or "").strip()


@dataclass
class StructuredRule(Rule):
    """结构化规则：代码审核。"""

    conditions: List[Dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.rule_category = RuleCategory.STRUCTURED
        if isinstance(self.severity, str):
            self.severity = Severity(self.severity)
        grain = str(self.text_audit_grain or "area").strip().lower()
        self.text_audit_grain = grain if grain in ("area", "item") else "area"

    def to_dict(self) -> Dict[str, Any]:
        d = self.base_dict()
        d["conditions"] = [dict(x) for x in (self.conditions or []) if isinstance(x, dict)]
        # 兼容列表/报告展示：补齐 rule_type / target_area_or_class
        if self.review_area == REVIEW_AREA_DRAWING:
            d["rule_type"] = RuleType.KNOWN_ANNOTATION.value
            dim_ids: List[str] = []
            for c in self.conditions or []:
                if not isinstance(c, dict):
                    continue
                raw = c.get("dimensionType")
                tid = str((raw.get("id") if isinstance(raw, dict) else raw) or "").strip()
                if tid and tid not in dim_ids:
                    dim_ids.append(tid)
            d["target_area_or_class"] = dim_ids[0] if len(dim_ids) == 1 else (
                ",".join(dim_ids) if dim_ids else REVIEW_AREA_DRAWING
            )
        else:
            d["rule_type"] = RuleType.TEXT_AREA.value
            d["target_area_or_class"] = self.review_area
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "StructuredRule":
        payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}
        conditions = data.get("conditions")
        if conditions is None:
            conditions = payload.get("conditions") or []
        review_area = str(data.get("review_area") or "").strip()
        if review_area not in VALID_REVIEW_AREAS:
            review_area = REVIEW_AREA_DRAWING
        created = str(data.get("created_at") or utc_now_iso())
        return cls(
            rule_id=str(data.get("rule_id") or data.get("id") or ""),
            name=str(data.get("name") or data.get("rule_id") or ""),
            rule_category=RuleCategory.STRUCTURED,
            review_area=review_area,
            text_audit_grain=_normalize_text_audit_grain(data),
            enabled=bool(data.get("enabled", True)),
            severity=Severity(str(data.get("severity") or Severity.WARNING.value)),
            version=int(data.get("version") or 1),
            created_at=created,
            updated_at=str(data.get("updated_at") or ""),
            deleted_at=(str(data["deleted_at"]) if data.get("deleted_at") else None),
            package_ids=parse_package_ids_from_dict(data),
            drawing_formats=_normalize_formats(data.get("drawing_formats")),
            rule_source=str(data.get("rule_source") or "industry_standard"),
            modification_suggestion=str(data.get("modification_suggestion") or ""),
            provenance=dict(data.get("provenance") or {}),
            conditions=[dict(x) for x in conditions if isinstance(x, dict)],
        )

    def validate(self) -> None:
        self.validate_base()
        if not self.conditions:
            raise ValueError("结构化规则缺少 conditions")


AnyRule = Union[NaturalLanguageRule, StructuredRule]


def rule_from_dict(data: Dict[str, Any]) -> AnyRule:
    cat = _infer_rule_category(data)
    if cat == RuleCategory.STRUCTURED:
        return StructuredRule.from_dict(data)
    return NaturalLanguageRule.from_dict(data)


# 兼容旧名：历史代码大量引用 RuleDefinition，语义等同自然语言规则
RuleDefinition = NaturalLanguageRule
