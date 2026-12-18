# -*- coding: utf-8 -*-
"""VLM 裁剪图竖长旋转校正单测。"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from dimension_service.modules.vlm.crop_orient import (
    orient_crop_for_vlm,
    should_rotate_crop_for_vlm,
)


def test_should_rotate_when_tall_enough():
    assert should_rotate_crop_for_vlm(100, 121, enabled=True, tall_ratio_threshold=1.2)
    assert not should_rotate_crop_for_vlm(100, 120, enabled=True, tall_ratio_threshold=1.2)


def test_should_not_rotate_when_disabled():
    assert not should_rotate_crop_for_vlm(100, 200, enabled=False, tall_ratio_threshold=1.2)


def test_orient_rotates_clockwise_90():
    # 竖条：上红下蓝
    img = Image.new("RGB", (20, 40), (255, 0, 0))
    bottom = Image.new("RGB", (20, 20), (0, 0, 255))
    img.paste(bottom, (0, 20))
    out, rotated = orient_crop_for_vlm(img, enabled=True, tall_ratio_threshold=1.2)
    assert rotated
    assert out.size == (40, 20)
    # 顺时针 90°：原顶部红色应在右侧
    assert out.getpixel((out.size[0] - 1, 0)) == (255, 0, 0)


def test_orient_skips_landscape_crop():
    img = Image.new("RGB", (120, 80), (128, 128, 128))
    out, rotated = orient_crop_for_vlm(img, enabled=True, tall_ratio_threshold=1.2)
    assert not rotated
    assert out.size == (120, 80)


def test_resolve_crop_orient_skips_datum_class():
    from dimension_service.modules.vlm.crop_orient import resolve_crop_orient_enabled

    skip = frozenset({"基准", "datum"})
    assert not resolve_crop_orient_enabled(
        "基准", global_enabled=True, skip_classes=skip
    )
    assert resolve_crop_orient_enabled(
        "孔标注", global_enabled=True, skip_classes=skip
    )


def test_encode_skips_rotation_for_skipped_class():
    import tempfile

    from dimension_service.modules.vlm.client import encode_image_to_base64

    img = Image.new("RGB", (20, 40), (255, 0, 0))
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        path = f.name
        img.save(path)
    try:
        url = encode_image_to_base64(
            path,
            class_name="基准",
            crop_orient_enabled=True,
            crop_orient_tall_ratio_threshold=1.2,
            crop_orient_skip_classes=frozenset({"基准"}),
        )
        assert url.startswith("data:image/png;base64,")
        # 竖图未旋转时 pad 后仍应为 40x40（宽<高，未交换）
        import base64
        from io import BytesIO

        raw = base64.b64decode(url.split(",", 1)[1])
        out = Image.open(BytesIO(raw))
        assert out.size == (40, 40)
    finally:
        Path(path).unlink(missing_ok=True)
