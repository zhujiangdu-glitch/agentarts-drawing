"""工程图滑动窗口切片几何（推理用）。

供 ``tiled_infer`` 生成滑窗位置；小图整图 letterbox，大图按 overlap 滑窗。
"""

from __future__ import annotations


def sliding_window_positions(w: int, h: int, tile_size: int, overlap: float) -> list[tuple[int, int]]:
    """生成滑动窗口左上角坐标；宽/高不足 tile 时该维仅 0。"""
    stride = max(1, int(round(tile_size * (1.0 - overlap))))

    if w <= tile_size:
        xs = [0]
    else:
        xs = list(range(0, w - tile_size + 1, stride))
        if xs[-1] + tile_size < w:
            xs.append(w - tile_size)

    if h <= tile_size:
        ys = [0]
    else:
        ys = list(range(0, h - tile_size + 1, stride))
        if ys[-1] + tile_size < h:
            ys.append(h - tile_size)

    return [(x, y) for y in ys for x in xs]


def build_tile_specs(
    w: int,
    h: int,
    tile_size: int,
    overlap: float,
    *,
    allow_upscale: bool,
) -> list[tuple[int, int, bool]]:
    """返回 [(x0, y0, letterbox), ...]。"""
    if w <= tile_size and h <= tile_size:
        return [(0, 0, True)]
    return [(x0, y0, False) for x0, y0 in sliding_window_positions(w, h, tile_size, overlap)]
