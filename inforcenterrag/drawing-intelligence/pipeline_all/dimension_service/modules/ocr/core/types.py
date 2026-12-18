"""OCR 推理内部数据结构定义。

职责：
- 定义滑动切分、双视角、中间产物路径及 pipeline 输出的数据类
- 为 ``core`` 子包各模块提供统一的类型契约

在 pipeline 中的位置：
- ``SlideConfig`` / ``DualViewConfig``：由 ``config.py`` 解析后传入 ``pipeline.py``
- ``TextBox``：滑动/双视角各阶段传递的检测框载体
- ``PipelineResult``：``run_sliding_dual_view_pipeline`` 的最终返回值

输入输出：
- 本模块仅定义类型，不产生运行时数据
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np


@dataclass
class TextBox:
    """单条 OCR 检测结果（多边形 + 文本 + 分数）。"""

    poly: np.ndarray  # 多边形顶点坐标，shape (N, 2)，原图或 tile 局部坐标系
    text: str  # 识别文本
    rec_score: float  # 识别置信度
    source: str  # 来源标记，如 orig / rot / slide
    tile: Optional[Tuple[int, int, int, int]] = None  # 来源 tile (x0,y0,x1,y1)，全图坐标


@dataclass
class SlideNestedMergeConfig:
    """滑动 OCR 阶段 2：跨 tile 嵌套去重（截断框 vs 完整框）。"""

    enabled: bool = True
    cover_frac: float = 0.72  # 小框面积落入大框的比例下限
    min_area_ratio: float = 1.3  # area(大)/area(小) 下限
    large_pad: float = 4.0  # 大框外扩像素后再判包含
    edge_eps: float = 3.0  # 框边贴 tile 裁剪边的判定容差（像素）


@dataclass
class SlideConfig:
    """滑动窗口切分 OCR 配置。"""

    enabled: bool = True  # 是否启用滑动切分
    max_length_thresh: int = 2000  # 图像长边超过此值才启用滑动
    clip_length: int = 2000  # 单个 tile 的裁剪边长（像素）
    overlap: float = 0.1  # 相邻 tile 重叠比例（0~1）
    iou_merge_thresh: float = 0.65  # 阶段 1 IoU 去重阈值（偏高以避免截断/完整框误并）
    nested_merge: SlideNestedMergeConfig = field(default_factory=SlideNestedMergeConfig)


@dataclass
class DualViewConfig:
    """双视角（原图 + 顺时针旋转 90°）合并配置。"""

    enabled: bool = True  # 是否启用双视角推理与合并
    large_pad: float = 4.0  # 大框 AABB 外扩像素，用于判断小框是否被包含
    cover_frac: float = 0.72  # 小框面积落入大框的比例阈值
    min_contained: int = 1  # 触发大吞小合并所需的最少被包含小框数
    rec_high: float = 0.8  # 高置信度大框优先保留的分数阈值
    iou_thresh: float = 0.7  # 原图/旋转图同位置框 IoU 去重阈值


@dataclass
class ArtifactPaths:
    """OCR 中间产物磁盘保存路径集合。"""

    orig_json: Optional[str] = None  # 原图滑动合并后 JSON
    orig_vis: Optional[str] = None  # 原图滑动合并后可视化图
    rot_json: Optional[str] = None  # 旋转图滑动合并后 JSON
    rot_vis: Optional[str] = None  # 旋转图滑动合并后可视化图
    merged_json: Optional[str] = None  # 双视角最终合并 JSON
    merged_vis: Optional[str] = None  # 双视角最终合并可视化图
    pipeline_stats_json: Optional[str] = None  # pipeline 统计信息 JSON


@dataclass
class PipelineResult:
    """滑动 + 双视角 pipeline 输出。"""

    texts: List[str]  # 最终保留的识别文本列表
    boxes: List[List[float]]  # 对应 AABB 框 [x1, y1, x2, y2]
    scores: List[float]  # 对应识别分数
    kept_boxes: List[TextBox]  # 保留的完整 TextBox 对象（含多边形）
    stats: Dict[str, Any] = field(default_factory=dict)  # pipeline 运行统计
