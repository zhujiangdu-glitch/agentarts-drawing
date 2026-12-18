"""PDF 动态栅格化策略测试。"""

from __future__ import annotations

import pytest

from dimension_service.dwg_drawing.raster import (
    RasterPolicy,
    RasterScaleError,
    resolve_raster_scale,
)


def test_a4_uses_target_dpi():
    # A4 landscape-ish 842x595 pt
    policy = RasterPolicy(target_dpi=150)
    result = resolve_raster_scale(842, 595, policy=policy)
    assert result.capped_by == "target"
    assert result.effective_dpi == pytest.approx(150.0)
    assert result.width_px == 1754
    assert result.height_px == 1240


def test_huge_page_capped_by_long_side():
    policy = RasterPolicy(target_dpi=150, max_long_side_px=14000, max_total_pixels=200_000_000)
    result = resolve_raster_scale(5262, 7450, policy=policy)
    assert result.capped_by == "long_side"
    assert result.height_px == 14000
    assert result.effective_dpi == pytest.approx(14000 / 7450 * 72, rel=1e-3)
    assert result.total_pixels <= policy.max_total_pixels


def test_huge_page_at_200_would_have_been_capped():
    policy = RasterPolicy(target_dpi=200, max_long_side_px=14000, max_total_pixels=200_000_000)
    result = resolve_raster_scale(5262, 7450, policy=policy)
    assert result.effective_dpi < 200
    assert result.height_px <= 14000


def test_default_policy_caps_huge_page_by_total_pixels():
    policy = RasterPolicy(target_dpi=150)
    result = resolve_raster_scale(5262, 7450, policy=policy)
    assert result.capped_by == "total_pixels"
    assert result.total_pixels <= policy.max_total_pixels

    policy = RasterPolicy(target_dpi=150, max_long_side_px=20000, max_total_pixels=50_000_000)
    result = resolve_raster_scale(5262, 7450, policy=policy)
    assert result.total_pixels <= 50_000_000
    assert result.capped_by in {"total_pixels", "long_side"}


def test_invalid_page_size():
    with pytest.raises(ValueError):
        resolve_raster_scale(0, 100, policy=RasterPolicy())


def test_impossible_cap_raises():
    policy = RasterPolicy(target_dpi=300, max_long_side_px=100, max_total_pixels=100)
    with pytest.raises(RasterScaleError):
        resolve_raster_scale(5262, 7450, policy=policy)
