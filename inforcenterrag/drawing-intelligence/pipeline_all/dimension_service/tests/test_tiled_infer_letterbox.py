"""letterbox 单 tile 坐标往返（小图 w,h <= tile_size）。"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from dimension_service.modules.symbol_detection.tiled_infer import _map_boxes_to_image


def _letterbox_params(w: int, h: int, tile_size: int = 1280) -> tuple[int, int, float, float]:
    ratio = tile_size / max(h, w)
    cw, ch = int(round(w * ratio)), int(round(h * ratio))
    dy, dx = (tile_size - ch) // 2, (tile_size - cw) // 2
    scale_x, scale_y = w / cw, h / ch
    return dx, dy, scale_x, scale_y


def _orig_to_canvas(xyxy: np.ndarray, *, w: int, h: int, dx: int, dy: int) -> np.ndarray:
    ratio = 1280 / max(h, w)
    cw, ch = int(round(w * ratio)), int(round(h * ratio))
    out = xyxy.copy().astype(np.float64)
    out[:, [0, 2]] = out[:, [0, 2]] * (cw / w) + dx
    out[:, [1, 3]] = out[:, [1, 3]] * (ch / h) + dy
    return out


def test_letterbox_map_boxes_roundtrip_bzj_h_09():
    """1240×878 小图：canvas 检测框逆变换应回到原图坐标。"""
    w, h = 1240, 878
    tile_size = 1280
    dx, dy, scale_x, scale_y = _letterbox_params(w, h, tile_size)

    orig = np.array(
        [
            [394.8, 409.1, 462.3, 444.7],
            [441.9, 591.4, 476.2, 652.3],
            [517.1, 595.2, 546.7, 639.9],
        ],
        dtype=np.float32,
    )
    canvas = _orig_to_canvas(orig, w=w, h=h, dx=dx, dy=dy)
    mapped = _map_boxes_to_image(
        canvas,
        w=w,
        h=h,
        tile_size=tile_size,
        offset_x=dx,
        offset_y=dy,
        scale_x=scale_x,
        scale_y=scale_y,
        letterbox=True,
    )
    np.testing.assert_allclose(mapped, orig, rtol=0, atol=1.0)


def test_sliding_tile_still_uses_offset_add():
    """大图滑窗分支仍为 canvas + offset，不受 letterbox 修复影响。"""
    w, h = 2000, 1500
    tile_size = 1280
    xyxy = np.array([[10.0, 20.0, 100.0, 80.0]], dtype=np.float32)
    mapped = _map_boxes_to_image(
        xyxy,
        w=w,
        h=h,
        tile_size=tile_size,
        offset_x=640,
        offset_y=320,
        scale_x=1.0,
        scale_y=1.0,
        letterbox=False,
    )
    np.testing.assert_allclose(mapped, np.array([[650.0, 340.0, 740.0, 400.0]]))
