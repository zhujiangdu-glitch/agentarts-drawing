"""[SHARED-DATA] 跨服务共享契约（文本四块 schema / 解析状态 / 区域坐标）。

供 text-extract、audit-model、standard、review-gateway 共用；
勿再从 drawing_review_service 反向依赖这些类型。
Phase 8 可整体迁入 drawing-intelligence/packages/shared。
"""

from pipeline_shared.model_registry import (
    active_version,
    resolve_model_weights,
    resolve_weights_from_section,
    try_resolve_model_weights,
)
from pipeline_shared.text_area import TEXT_AREA_LABELS, TEXT_AREA_TARGETS, TextAreaData
from pipeline_shared.text_parse_status import assess_text_parse_outcome, load_merged_sources_errors
from pipeline_shared.text_regions import (
    cluster_and_merge_boxes,
    compute_text_area_regions,
    region_boxes_for_area,
)

__all__ = [
    "TEXT_AREA_LABELS",
    "TEXT_AREA_TARGETS",
    "TextAreaData",
    "active_version",
    "assess_text_parse_outcome",
    "load_merged_sources_errors",
    "cluster_and_merge_boxes",
    "compute_text_area_regions",
    "region_boxes_for_area",
    "resolve_model_weights",
    "resolve_weights_from_section",
    "try_resolve_model_weights",
]
