"""结果合并、排序与导出。

职责：
    将 VLM 与 OCR 两路识别结果去重合并，按版面 ROI 分区排序，格式化后导出
    CSV、merged.json 及带序号标注框的可视化图。

在 pipeline 中的位置：
    OCR 与 VLM 并行识别完成后的最终阶段，由 DimensionExtractionPipeline 调用。
"""

from .export import draw_sorted_boxes, save_export_csv, save_merged_json
from .merge import merge_sources
from .organize import build_export_rows

__all__ = [
    "build_export_rows",
    "draw_sorted_boxes",
    "merge_sources",
    "save_export_csv",
    "save_merged_json",
]
