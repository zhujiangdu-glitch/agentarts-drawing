# -*- coding: utf-8 -*-
"""规则数据模型 API 视图（供前端 /api/rules/schema）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore

_SERVICE_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RULE_MODEL_PATH = _SERVICE_ROOT / "config" / "rule_data_model.yaml"

TEXT_REVIEW_AREAS = frozenset(
    {"title_block", "bom", "revisions", "technical_requirements", "additional_block"}
)
DRAWING_REVIEW_AREA = "drawing_area"


def load_rule_data_model(path: Path | None = None) -> Dict[str, Any]:
    p = path or DEFAULT_RULE_MODEL_PATH
    if not p.is_file():
        raise FileNotFoundError(f"规则数据模型不存在: {p}")
    if yaml is None:
        raise RuntimeError("PyYAML 未安装，无法加载规则数据模型")
    with open(p, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def review_area_enum_items(doc: Dict[str, Any] | None = None) -> List[Dict[str, Any]]:
    d = doc or load_rule_data_model()
    enums = d.get("enums") or {}
    items = enums.get("review_area") or []
    return [x for x in items if isinstance(x, dict) and x.get("id")]


def rule_model_api_payload(*, audit_schema_version: str = "") -> Dict[str, Any]:
    doc = load_rule_data_model()
    types = doc.get("types") or []
    review_areas = review_area_enum_items(doc)
    return {
        "ok": True,
        "meta": doc.get("meta") or {},
        "store": doc.get("store") or {},
        "enums": doc.get("enums") or {},
        "routing": doc.get("routing") or [],
        "text_review_areas": list(doc.get("text_review_areas") or TEXT_REVIEW_AREAS),
        "drawing_review_area": doc.get("drawing_review_area") or DRAWING_REVIEW_AREA,
        "review_areas": review_areas,
        "types": types,
        "invariants": doc.get("invariants") or [],
        "examples": doc.get("examples") or {},
        "audit_schema_version": audit_schema_version,
        "type_index": [
            {"id": t.get("id"), "label_zh": t.get("label_zh")} for t in types if t.get("id")
        ],
    }
