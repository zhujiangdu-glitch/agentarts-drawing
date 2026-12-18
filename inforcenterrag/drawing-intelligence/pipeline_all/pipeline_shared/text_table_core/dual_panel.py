"""双面板开关（PDF / DWG 分环境变量，逻辑共用）。"""

from __future__ import annotations

import os
from typing import List, Optional

from pipeline_shared.text_table_core.tags import tags_need_dual_panel

CROP_PANEL_DESC = (
    "输入图像为区域 **原图切图**（无右侧参考面板）。\n"
    "  - **所有输出文本以原图为准**。\n"
)

DUAL_PANEL_DESC = (
    "输入图像为 **左右等宽拼接双面板**（同一裁片尺寸）：\n"
    "  - **左栏「原图」**：区域原始切图；**所有输出文本以左栏为准**。\n"
    "  - **右栏「参考」**：白底同布局参考图，仅供对照。\n"
)


def _flag_on(env_key: str) -> bool:
    flag = os.environ.get(env_key, "").strip().lower()
    return flag in {"1", "true", "yes", "on"}


def pdf_needs_dual_panel(
    tags: Optional[List[str]] = None,
    *,
    region_type: str = "",
    yaml_enabled: bool = False,
) -> bool:
    if str(region_type or "").strip().lower() == "note":
        return False
    if not (_flag_on("PDF_USE_DUAL_PANEL") or yaml_enabled):
        return False
    return tags_need_dual_panel(list(tags or []))


def dwg_needs_dual_panel(
    tags: Optional[List[str]] = None,
    *,
    region_type: str = "",
    yaml_enabled: bool = False,
) -> bool:
    if str(region_type or "").strip().lower() == "note":
        return False
    if not (_flag_on("DWG_USE_DUAL_PANEL") or yaml_enabled):
        return False
    return tags_need_dual_panel(list(tags or []))
