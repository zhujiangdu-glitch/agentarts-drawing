"""VLM 裁切与 JSON 解析小工具（自 classify_prt_table_by_vlm 抽取）。"""

from __future__ import annotations

import json
import re

from PIL import Image


def crop_table_from_page(
    page_img: Image.Image,
    bounds: tuple[float, float, float, float],
    *,
    page_h: float,
    scale: float,
    padding_pt: float = 2.0,
) -> Image.Image:
    xmin, ymin, xmax, ymax = bounds
    xmin -= padding_pt
    ymin -= padding_pt
    xmax += padding_pt
    ymax += padding_pt

    left = max(0, int(xmin * scale))
    right = min(page_img.width, int(xmax * scale) + 1)
    top = max(0, int((page_h - ymax) * scale))
    bottom = min(page_img.height, int((page_h - ymin) * scale) + 1)
    if right <= left or bottom <= top:
        raise ValueError(f"无效裁切区域: {bounds}")
    return page_img.crop((left, top, right, bottom))


def parse_json_from_vlm(text: str) -> dict:
    text = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1).strip()
    return json.loads(text)
