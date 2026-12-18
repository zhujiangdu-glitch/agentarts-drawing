from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path
from typing import Any

import cv2

from creat_md.layout_engine import predict_layout_raw
from creat_md.layout_utils import parse_layout_boxes
from creat_md.page_bands import load_layout_from_json

logger = logging.getLogger(__name__)

# BGR，与常见版面可视化区分
_LABEL_COLORS: dict[str, tuple[int, int, int]] = {
    "table": (0, 140, 255),
    "image": (255, 128, 0),
    "chart": (0, 200, 0),
    "text": (80, 80, 255),
    "paragraph_title": (255, 0, 255),
    "figure_title": (0, 255, 255),
    "table_title": (255, 140, 0),
    "header": (128, 128, 128),
    "footer": (160, 160, 160),
    "header_image": (200, 200, 0),
    "number": (180, 180, 180),
}


def layout_paths(layout_dir: Path, page_index: int) -> tuple[Path, Path]:
    """返回 (json_path, vis_jpg_path)，命名与 001版面检测demo 一致。"""
    return (
        layout_dir / f"res_page_{page_index}.json",
        layout_dir / f"page_{page_index}.jpg",
    )


def _enrich_layout_json(
    json_path: Path,
    *,
    pdf_path: Path,
    page_index: int,
    image_path: Path,
    layout_model: str,
    source: str,
) -> None:
    """在已有 JSON 上补充元数据，便于追溯。"""
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return
    if not isinstance(data, dict):
        return
    data["input_path"] = str(pdf_path)
    data["page_index"] = page_index
    data["render_image"] = str(image_path)
    data["layout_model"] = layout_model
    data["layout_source"] = source
    json_path.write_text(json.dumps(data, ensure_ascii=False, indent=4), encoding="utf-8")


def draw_layout_visualization(
    image_path: Path,
    layout_data: dict[str, Any],
    out_path: Path,
    *,
    img_w: int | None = None,
    img_h: int | None = None,
) -> None:
    """根据 res_page_*.json 在渲染页上绘制检测框。"""
    img = cv2.imread(str(image_path))
    if img is None:
        raise FileNotFoundError(f"无法读取: {image_path}")
    h, w = img.shape[:2]
    if img_w is None or img_h is None:
        img_w, img_h = w, h

    boxes = parse_layout_boxes(layout_data, img_w, img_h)
    vis = img.copy()
    for item in boxes:
        label = item["label"]
        x1, y1, x2, y2 = item["box"]
        color = _LABEL_COLORS.get(label, (0, 255, 0))
        cv2.rectangle(vis, (x1, y1), (x2, y2), color, 2)
        tag = f"{label}"
        cv2.putText(
            vis, tag, (x1, max(y1 - 4, 12)),
            cv2.FONT_HERSHEY_SIMPLEX, 0.45, color, 1, cv2.LINE_AA,
        )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out_path), vis)


def save_layout_from_predict_result(
    res: Any,
    *,
    page_index: int,
    image_path: Path,
    pdf_path: Path,
    layout_dir: Path,
    layout_model: str,
) -> Path:
    """在线推理结果落盘：Paddle 原生 save，或远程 dict JSON + 可视化。"""
    layout_dir.mkdir(parents=True, exist_ok=True)
    json_path, vis_path = layout_paths(layout_dir, page_index)

    if hasattr(res, "save_to_json") and callable(getattr(res, "save_to_json")):
        res.save_to_json(save_path=str(json_path))
        if hasattr(res, "save_to_img"):
            res.save_to_img(save_path=str(vis_path))
    else:
        payload = res if isinstance(res, dict) else {"boxes": []}
        json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=4), encoding="utf-8")
        draw_layout_visualization(image_path, payload, vis_path)

    _enrich_layout_json(
        json_path,
        pdf_path=pdf_path,
        page_index=page_index,
        image_path=image_path,
        layout_model=layout_model,
        source="predict",
    )
    logger.info("版面结果已保存: %s , %s", json_path.name, vis_path.name)
    return json_path


def copy_or_save_layout_page(
    page_index: int,
    image_path: Path,
    pdf_path: Path,
    layout_dir: Path,
    *,
    layout_model: str,
    external_json_dir: Path | None,
    save_layout: bool,
) -> tuple[list[dict[str, Any]], Path | None]:
    """
    获取当前页 pipeline 用的 box 列表，并将原始版面结果写入 layout_dir。

    :return: (scaled_boxes, json_path)
    """
    layout_dir.mkdir(parents=True, exist_ok=True)
    json_path, vis_path = layout_paths(layout_dir, page_index)

    if external_json_dir:
        src = external_json_dir / f"res_page_{page_index}.json"
        if src.is_file():
            if save_layout:
                if src.resolve() != json_path.resolve():
                    shutil.copy2(src, json_path)
                _enrich_layout_json(
                    json_path,
                    pdf_path=pdf_path,
                    page_index=page_index,
                    image_path=image_path,
                    layout_model=layout_model,
                    source="imported",
                )
                data = json.loads(json_path.read_text(encoding="utf-8"))
                draw_layout_visualization(image_path, data, vis_path)
                logger.info("版面结果（自 %s 导入）: %s", external_json_dir.name, json_path)
            img = cv2.imread(str(image_path))
            h, w = img.shape[:2]
            boxes = load_layout_from_json(json_path if save_layout else src, w, h)
            return boxes, json_path if save_layout else None
        logger.warning(
            "未找到版面 JSON res_page_%d.json，改为在线推理", page_index,
        )

    if save_layout:
        boxes, res = predict_layout_raw(image_path, layout_model)
        save_layout_from_predict_result(
            res,
            page_index=page_index,
            image_path=image_path,
            pdf_path=pdf_path,
            layout_dir=layout_dir,
            layout_model=layout_model,
        )
        return boxes, json_path

    from creat_md.layout_engine import predict_layout_boxes

    return predict_layout_boxes(image_path, layout_model), None
