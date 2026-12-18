"""校正逆变换 round-trip：制造旋转 → 按 detected 校正 → 应回到原图。"""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from orientation_service.correct import apply_rotation_correction

# 与离线 prepare_dataset.rotate_clockwise 一致：制造顺时针偏转
_APPLY_CLOCKWISE = {
    0: None,
    90: "ROTATE_270",
    180: "ROTATE_180",
    270: "ROTATE_90",
}


def _rotate_clockwise(img: Image.Image, deg: int) -> Image.Image:
    name = _APPLY_CLOCKWISE.get(deg)
    if name is None:
        return img.copy()
    return img.transpose(getattr(Image.Transpose, name))


@pytest.mark.parametrize("deg", [0, 90, 180, 270])
def test_correction_roundtrip(tmp_path: Path, deg: int) -> None:
    src = tmp_path / "upright.png"
    rotated = tmp_path / f"rotated_{deg}.png"
    restored = tmp_path / f"restored_{deg}.png"

    upright = Image.new("RGB", (120, 80), color=(255, 255, 255))
    upright.paste((255, 0, 0), (100, 10, 118, 70))  # 右侧红条，便于区分朝向
    upright.save(src)

    _rotate_clockwise(upright, deg).save(rotated)
    apply_rotation_correction(rotated, restored, deg)

    with Image.open(src) as expected, Image.open(restored) as got:
        assert got.size == expected.size
        assert list(got.getdata()) == list(expected.getdata())


def test_correction_real_job_source_90deg(tmp_path: Path) -> None:
    """回归：横版原图 detected=90° 校正后应为可读竖版（非倒置）。"""
    src_path = Path(
        "/home/ht0820/tfs/InforCenterRAG/drawing-intelligence/pipeline_all/"
        "drawing_review_service/data/staging/resolve/"
        "ef972ae74ad04250bfa21f4f4488ed04/pages/page_001of001.png"
    )
    if not src_path.is_file():
        pytest.skip("回归样例原图不存在")

    out = tmp_path / "page_upright.png"
    apply_rotation_correction(src_path, out, 90)

    with Image.open(src_path) as src, Image.open(out) as upright:
        assert upright.size == (src.size[1], src.size[0])
        # 标题栏应在下方区域（校正后 y 较大）；错误映射会倒置到上方
        px_top = upright.getpixel((400, 200))
        px_bottom = upright.getpixel((400, upright.size[1] - 200))
        assert sum(px_bottom) < sum(px_top), "标题栏应落在图像下半区"
