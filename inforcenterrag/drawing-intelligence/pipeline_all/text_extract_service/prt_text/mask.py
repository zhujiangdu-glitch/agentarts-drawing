"""PRT mask 参数（内缩置白 + 重填标注）。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any


@dataclass
class PrtMaskConfig:
    shrink_pt: float = 0.5
    shrink_ratio: float = 0.08
    crop_padding_pt: float = 2.0
    label_max_font: int = 14
    label_padding_px: int = 1
    skip_empty_text: bool = True


def prt_mask_config_from_raw(raw: dict[str, Any] | None) -> PrtMaskConfig:
    block = dict(raw or {})
    return PrtMaskConfig(
        shrink_pt=float(os.environ.get("PRT_MASK_SHRINK_PT", block.get("shrink_pt", 0.5))),
        shrink_ratio=float(os.environ.get("PRT_MASK_SHRINK_RATIO", block.get("shrink_ratio", 0.08))),
        crop_padding_pt=float(os.environ.get("PRT_CROP_PADDING_PT", block.get("crop_padding_pt", 2.0))),
        label_max_font=int(os.environ.get("PRT_MASK_LABEL_MAX_FONT", block.get("label_max_font", 14))),
        label_padding_px=int(os.environ.get("PRT_MASK_LABEL_PADDING_PX", block.get("label_padding_px", 1))),
        skip_empty_text=str(
            os.environ.get("PRT_MASK_SKIP_EMPTY_TEXT", block.get("skip_empty_text", True))
        ).strip().lower() not in {"0", "false", "no", "off"},
    )
