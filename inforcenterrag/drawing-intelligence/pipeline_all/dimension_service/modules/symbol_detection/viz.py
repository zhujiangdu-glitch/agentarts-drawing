"""特殊符号检测框可视化（PIL 绘制，不依赖 Ultralytics Results）。"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

import cv2
import numpy as np

logger = logging.getLogger(__name__)

_CLASS_COLORS_BGR = [
    (189, 114, 0),
    (25, 83, 217),
    (32, 177, 237),
    (142, 47, 126),
    (48, 172, 119),
    (238, 190, 77),
    (47, 20, 162),
    (204, 51, 204),
    (64, 64, 64),
    (0, 127, 255),
]

# dimension_service/modules/symbol_detection/viz.py → dimension_service/
_PKG_ROOT = Path(__file__).resolve().parents[2]
_FONT_CANDIDATES = (
    _PKG_ROOT / "assets" / "fonts" / "simfang.ttf",
    Path("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc"),
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.otf"),
    Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
)


def _get_font(size: int):
    from PIL import ImageFont

    for path in _FONT_CANDIDATES:
        if not path.is_file():
            continue
        try:
            return ImageFont.truetype(str(path), size=size)
        except OSError:
            continue
    logger.warning(
        "未找到可用的 CJK 字体（已尝试: %s），检测框中文标签可能无法正确显示",
        ", ".join(str(p) for p in _FONT_CANDIDATES),
    )
    return ImageFont.load_default()


def _resolve_name(names: object, cid: int) -> str:
    nm = names.get(cid) if isinstance(names, dict) else None
    if nm is None and hasattr(names, "__getitem__"):
        try:
            nm = names[cid]
        except Exception:
            nm = str(cid)
    return str(nm) if nm is not None else str(cid)


def _imwrite_bgr(path: Path, img_bgr: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if cv2.imwrite(str(path), img_bgr):
        return
    ext = (path.suffix.lower() or ".png").replace(".jpeg", ".jpg")
    if ext not in (".png", ".jpg", ".bmp", ".webp"):
        ext = ".png"
    ok, buf = cv2.imencode(ext, img_bgr)
    if not ok:
        raise OSError(f"无法写入图像: {path}")
    path.write_bytes(buf.tobytes())


def plot_detection_boxes(
    img_bgr: np.ndarray,
    detections: List[Dict[str, Any]],
    names: object,
    out_path: str,
    *,
    line_width: int = 2,
    font_size: Optional[int] = None,
) -> None:
    """在原图 BGR 上绘制检测框与类别标签。"""
    from PIL import Image, ImageDraw

    if not detections:
        _imwrite_bgr(Path(out_path), img_bgr.copy())
        return

    h, w = img_bgr.shape[:2]
    fs = max(12, int(font_size or max(12, int(0.016 * w) + 2)))
    font = _get_font(fs)
    pil = Image.fromarray(cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB))
    draw = ImageDraw.Draw(pil)

    for det in detections:
        cid = int(det.get("class_id", 0))
        x1, y1, x2, y2 = det["xyxy"]
        conf = float(det.get("confidence", 0))
        bgr = _CLASS_COLORS_BGR[cid % len(_CLASS_COLORS_BGR)]
        color_rgb = (bgr[2], bgr[1], bgr[0])
        label = f"{det.get('class_name') or _resolve_name(names, cid)} {conf:.2f}"
        draw.rectangle(
            [x1, y1, x2, y2],
            outline=color_rgb,
            width=max(1, line_width),
        )
        text_bbox = draw.textbbox((0, 0), label, font=font)
        text_h = text_bbox[3] - text_bbox[1]
        text_y = max(0, y1 - text_h - 2)
        draw.text((x1, text_y), label, fill=color_rgb, font=font)

    out = cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)
    _imwrite_bgr(Path(out_path), out)
