"""检测框几何运算与坐标变换。

职责：
- 多边形 ↔ AABB 转换、原图/旋转图坐标映射
- IoU、IoA、外扩等几何度量，供滑动合并与双视角合并使用

在 pipeline 中的位置：
- 被 ``sliding.py``（tile 坐标偏移、IoU 合并）、``dual_view.py``（旋转映射、包含判断）、
  ``artifacts.py``（AABB 导出）及 ``pipeline.py``（边界过滤）调用

输入输出：
- 输入：``np.ndarray`` 多边形或 ``(x1,y1,x2,y2)`` 元组
- 输出：变换后的坐标或浮点几何度量值
"""
from __future__ import annotations

from typing import List, Tuple

import numpy as np

from .types import TextBox


# ---------- 多边形与 AABB ----------
def poly_to_xyxy(poly: np.ndarray) -> Tuple[float, float, float, float]:
    """将多边形顶点转为轴对齐包围盒 (x1, y1, x2, y2)。

    Args:
        poly: 顶点数组，shape (N, 2)。

    Returns:
        最小外接 AABB 四角坐标。
    """
    p = np.asarray(poly, dtype=np.float64).reshape(-1, 2)
    return float(p[:, 0].min()), float(p[:, 1].min()), float(p[:, 0].max()), float(p[:, 1].max())


# ---------- 坐标变换（原图 ↔ 旋转全图） ----------
def map_rot_poly_to_orig_xy(poly_rot: np.ndarray, height_orig: int) -> np.ndarray:
    """将旋转全图坐标系的多边形映射回原图坐标系。

    对应 OpenCV ``ROTATE_90_CLOCKWISE`` 的逆变换。

    Args:
        poly_rot: 旋转全图坐标系下的多边形顶点。
        height_orig: 原图高度（像素）。

    Returns:
        原图坐标系下的多边形，dtype float32。
    """
    h0 = float(height_orig)
    p = np.asarray(poly_rot, dtype=np.float64).reshape(-1, 2)
    out = np.empty_like(p)
    out[:, 0] = p[:, 1]
    out[:, 1] = h0 - 1.0 - p[:, 0]
    return out.astype(np.float32)


def map_orig_poly_to_rot_full(poly_orig: np.ndarray, height_orig: int) -> np.ndarray:
    """将原图全图多边形映射到旋转全图坐标系。

    Args:
        poly_orig: 原图坐标系下的多边形顶点。
        height_orig: 原图高度（像素）。

    Returns:
        旋转全图坐标系下的多边形，dtype float32。
    """
    h0 = float(height_orig)
    p = np.asarray(poly_orig, dtype=np.float64).reshape(-1, 2)
    out = np.empty_like(p)
    out[:, 0] = h0 - 1.0 - p[:, 1]
    out[:, 1] = p[:, 0]
    return out.astype(np.float32)


# ---------- AABB 度量 ----------
def aabb_area(xy: Tuple[float, float, float, float]) -> float:
    """计算 AABB 面积。"""
    x1, y1, x2, y2 = xy
    return max(0.0, x2 - x1) * max(0.0, y2 - y1)


def expand_xyxy(xy: Tuple[float, float, float, float], pad: float) -> Tuple[float, float, float, float]:
    """AABB 四边外扩 pad 像素。"""
    x1, y1, x2, y2 = xy
    return x1 - pad, y1 - pad, x2 + pad, y2 + pad


def ioa_small_in_large(
    large_xy: Tuple[float, float, float, float],
    small_xy: Tuple[float, float, float, float],
) -> float:
    """计算小框面积中有多少比例落在大框（AABB）内（Intersection over Small Area）。

    Args:
        large_xy: 大框 AABB。
        small_xy: 小框 AABB。

    Returns:
        交集面积 / 小框面积；小框面积趋近 0 时返回 0。
    """
    lx1, ly1, lx2, ly2 = large_xy
    sx1, sy1, sx2, sy2 = small_xy
    ix1, iy1 = max(lx1, sx1), max(ly1, sy1)
    ix2, iy2 = min(lx2, sx2), min(ly2, sy2)
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    sa = max(0.0, sx2 - sx1) * max(0.0, sy2 - sy1)
    return inter / sa if sa > 1e-6 else 0.0


def box_iou(
    a: Tuple[float, float, float, float], b: Tuple[float, float, float, float]
) -> float:
    """计算两个 AABB 的 IoU（交并比）。"""
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    if inter <= 0:
        return 0.0
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    return inter / (area_a + area_b - inter + 1e-6)


# ---------- 多边形偏移与边界过滤 ----------
def offset_poly(poly: np.ndarray, dx: float, dy: float) -> np.ndarray:
    """将多边形整体平移 (dx, dy)，用于 tile 局部坐标 → 全图坐标。"""
    out = np.asarray(poly, dtype=np.float32).reshape(-1, 2).copy()
    out[:, 0] += dx
    out[:, 1] += dy
    return out


def filter_boxes_in_bounds(boxes: List[TextBox], width: int, height: int) -> List[TextBox]:
    """丢弃中心点落在图像外的检测框。

    Args:
        boxes: 待过滤的 TextBox 列表。
        width: 图像宽度。
        height: 图像高度。

    Returns:
        中心点在 [0, width) × [0, height) 内的框列表。
    """
    out: List[TextBox] = []
    for b in boxes:
        p = np.asarray(b.poly, dtype=np.float64).reshape(-1, 2)
        cx, cy = float(p[:, 0].mean()), float(p[:, 1].mean())
        if 0 <= cx < width and 0 <= cy < height:
            out.append(b)
    return out
