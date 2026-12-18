"""结果落盘：CSV、可视化、merged.json。

职责：
    将合并字典与排序后的导出行持久化到磁盘，并绘制带序号与来源色标的标注框图。

在 pipeline 中的位置：
    pipeline 最终产物输出阶段，由 DimensionExtractionPipeline 在 save_artifacts 时调用。
"""

from __future__ import annotations

import csv
import json
import os
from typing import Any, Dict, List

from PIL import Image, ImageDraw, ImageFont


def _load_tiny_font(size: int = 11):
    """加载可用于标注序号的小号 TrueType 字体。

    按常见 Linux 字体路径依次尝试，全部失败时回退到 PIL 默认位图字体。

    Args:
        size: 字号（像素）。

    Returns:
        ImageFont 实例。
    """
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.otf",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttf",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    ]
    for p in candidates:
        if os.path.isfile(p):
            try:
                return ImageFont.truetype(p, size)
            except OSError:
                continue
    return ImageFont.load_default()


def save_merged_json(merged: Dict[str, Any], path: str) -> None:
    """将合并结果写入 JSON 文件。

    Args:
        merged: merge_sources 返回的字典。
        path: 输出文件路径；父目录不存在时自动创建。
    """
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(merged, f, ensure_ascii=False, indent=2)


def save_export_csv(rows: List[Dict[str, Any]], csv_path: str) -> None:
    """将导出行列表写入 UTF-8 BOM 编码的 CSV 文件。

    Args:
        rows: build_export_rows 返回的导出行列表。
        csv_path: 输出 CSV 路径。
    """
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "序号",
                "区域",
                "来源",
                "原文",
                "vlm_json",
                "描述",
                "置信度",
                "标记",
                "检测框",
                "尺寸属性",
                "尺寸属性_en",
            ]
        )
        for r in rows:
            conf = r.get("confidence")
            conf_str = f"{float(conf):.4f}" if conf is not None else ""
            w.writerow(
                [
                    r["index"],
                    r.get("region", ""),
                    r["source"],
                    r.get("content", ""),
                    r.get("vlm_json", ""),
                    r.get("summary", ""),
                    conf_str,
                    r.get("artifact_tag", ""),
                    r.get("detection_box", ""),
                    r.get("dimension_attributes_zh", ""),
                    r.get("dimension_attributes_en", ""),
                ]
            )


def draw_sorted_boxes(
    image_path: str,
    rows: List[Dict[str, Any]],
    out_path: str,
    *,
    line_width: int = 1,
    font_size: int = 16,
) -> None:
    """在底图上绘制带序号的检测框可视化图。

    颜色规则：YOLO 红、OCR 蓝；被后处理过滤的 OCR 行按 filter_rule 区分色调。

    Args:
        image_path: 底图路径（通常为 masked 图）。
        rows: build_export_rows 返回的导出行列表。
        out_path: 输出图片路径。
        line_width: 框线宽度（像素）。
        font_size: 序号标注字号。
    """
    img = Image.open(image_path).convert("RGB")
    draw = ImageDraw.Draw(img)
    font = _load_tiny_font(font_size)
    for r in rows:
        x1, y1, x2, y2 = [int(round(v)) for v in r["xyxy"]]
        if r.get("artifact_filtered"):
            rule = str(r.get("filter_rule") or "")
            if rule == "overlap":
                color = (220, 170, 100)  # 重叠过滤：暖黄
            elif rule == "nested":
                color = (160, 180, 210)  # 嵌套过滤：淡蓝灰
            else:
                color = (180, 180, 180)  # 其他过滤：灰
        elif r["source"] == "YOLO":
            color = (255, 80, 80)  # YOLO/VLM：红
        else:
            color = (60, 120, 220)  # OCR：蓝
        draw.rectangle([x1, y1, x2, y2], outline=color, width=line_width)
        label = str(r["index"])
        ty = y1 - font_size - 3
        if ty < 0:
            ty = y1 + 2  # 框贴近顶部时序号画在框内
        draw.text(
            (x1 + 1, ty),
            label,
            font=font,
            fill=color,
            stroke_width=1,
            stroke_fill=(255, 255, 255),
        )
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    img.save(out_path)
