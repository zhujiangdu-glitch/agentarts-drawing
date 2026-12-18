"""[GATEWAY-PROXY] 兼容 shim：实现见 pipeline_shared.text_regions。"""

from pipeline_shared.text_regions import (  # noqa: F401
    cluster_and_merge_boxes,
    compute_text_area_regions,
    region_boxes_for_area,
)

__all__ = [
    "cluster_and_merge_boxes",
    "compute_text_area_regions",
    "region_boxes_for_area",
]
