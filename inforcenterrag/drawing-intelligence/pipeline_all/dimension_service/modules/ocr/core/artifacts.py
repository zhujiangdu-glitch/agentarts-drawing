"""OCR 中间产物序列化与可视化。

职责：
- 将 ``TextBox`` 列表转为 Paddle 官方风格的 JSON 结果字典
- 借助 PaddleX ``OCRResult`` 生成可视化图并写入磁盘

在 pipeline 中的位置：
- 被 ``pipeline.py`` 在推理各阶段结束后调用（当 ``ArtifactPaths`` 非空时）
- 不参与业务决策，仅用于调试与结果存档

输入输出：
- 输入：``TextBox`` 列表、BGR 图像、保存路径
- 输出：JSON 文件、PNG 可视化图，或内存中的 Paddle 风格字典
"""
from __future__ import annotations

import copy
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np

from .geometry import poly_to_xyxy
from .types import TextBox


# ---------- Paddle 风格结果模板 ----------
def empty_res_dict(input_path: str) -> Dict[str, Any]:
    """构造空的 Paddle OCR 结果字典模板。"""
    return {
        "input_path": input_path,
        "page_index": None,
        "model_settings": {"use_doc_preprocessor": False, "use_textline_orientation": True},
        "dt_polys": [],
        "rec_texts": [],
        "rec_scores": [],
        "rec_polys": [],
        "rec_boxes": [],
        "text_type": "general",
        "textline_orientation_angles": [],
        "text_rec_score_thresh": 0.0,
        "return_word_box": False,
    }


def textboxes_to_res_dict(boxes: List[TextBox], input_path: str) -> Dict[str, Any]:
    """将 TextBox 列表转为 Paddle 风格结果字典（无模板继承）。

    Args:
        boxes: 待序列化的 TextBox 列表。
        input_path: 输入图像路径标识。

    Returns:
        含 rec_texts / rec_polys / rec_boxes 等字段的字典。
    """
    return merged_res_like_template(empty_res_dict(input_path), boxes, input_path)


def merged_res_like_template(template: Dict[str, Any], kept: List[TextBox], input_path: str) -> Dict[str, Any]:
    """基于模板字典填充 TextBox 列表，保留模板中的模型设置等元数据。

    Args:
        template: 参考模板（通常来自首个非空 predict 页）。
        kept: 待写入的 TextBox 列表。
        input_path: 输入图像路径标识。

    Returns:
        填充完毕的 Paddle 风格结果字典。
    """
    out = empty_res_dict(input_path)
    for k in (
        "page_index",
        "model_settings",
        "text_det_params",
        "text_type",
        "text_rec_score_thresh",
        "return_word_box",
    ):
        if k in template:
            out[k] = copy.deepcopy(template[k])
    polys: List[Any] = []
    texts: List[str] = []
    scores: List[float] = []
    boxes: List[List[int]] = []
    for b in kept:
        arr = np.asarray(b.poly, dtype=np.float64).reshape(-1, 2)
        polys.append(arr.astype(float).tolist())
        texts.append(b.text)
        scores.append(float(b.rec_score))
        x1, y1 = float(arr[:, 0].min()), float(arr[:, 1].min())
        x2, y2 = float(arr[:, 0].max()), float(arr[:, 1].max())
        boxes.append([int(round(x1)), int(round(y1)), int(round(x2)), int(round(y2))])
    out["input_path"] = input_path
    out["dt_polys"] = polys
    out["rec_texts"] = texts
    out["rec_scores"] = scores
    out["rec_polys"] = polys
    out["rec_boxes"] = boxes
    if "textline_orientation_angles" in out:
        out["textline_orientation_angles"] = [0] * len(kept)
    return out


# ---------- 官方可视化 ----------
def build_official_ocr_result(
    bgr: np.ndarray,
    boxes: List[TextBox],
    input_path: str,
    template_page: Any = None,
) -> Any:
    """构造 PaddleX ``OCRResult`` 对象，供官方 ``save_to_img`` 使用。

    Args:
        bgr: BGR 输入图像。
        boxes: 待可视化的 TextBox 列表。
        input_path: 输入图像路径标识。
        template_page: 可选的 predict 页模板，用于继承字体等设置。

    Returns:
        PaddleX ``OCRResult`` 实例。
    """
    from paddlex.inference.pipelines.ocr.result import OCRResult
    from paddlex.utils.fonts import SIMFANG_FONT

    template_dict: Dict[str, Any] = {}
    if template_page is not None and hasattr(template_page, "keys"):
        template_dict = dict(template_page)
    data = merged_res_like_template(template_dict or empty_res_dict(input_path), boxes, input_path)
    polys = [np.asarray(p, dtype=np.float32) for p in data["rec_polys"]]
    data["rec_polys"] = polys
    data["dt_polys"] = polys
    data["doc_preprocessor_res"] = {"output_img": bgr}
    fonts = template_dict.get("vis_fonts")
    data["vis_fonts"] = fonts if fonts else [SIMFANG_FONT]  # noqa: SIMFANG_FONT from paddlex
    ms = dict(data.get("model_settings") or {})
    ms["use_doc_preprocessor"] = False
    data["model_settings"] = ms
    return OCRResult(data)


def save_official_vis(
    bgr: np.ndarray,
    boxes: List[TextBox],
    input_path: str,
    vis_path: str,
    template_page: Any = None,
) -> None:
    """将 TextBox 列表渲染为官方风格可视化图并保存。

    Args:
        bgr: BGR 输入图像。
        boxes: 待可视化的 TextBox 列表。
        input_path: 输入图像路径标识。
        vis_path: 可视化图保存路径。
        template_page: 可选的 predict 页模板。
    """
    p = Path(vis_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    page = build_official_ocr_result(bgr, boxes, input_path, template_page)
    page.save_to_img(str(p))


# ---------- JSON 序列化工具 ----------
def to_jsonable(obj: Any) -> Any:
    """将 numpy / Path 等不可 JSON 序列化对象递归转为原生 Python 类型。"""
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, np.bool_):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.floating):
        return float(obj)
    if isinstance(obj, Mapping):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(x) for x in obj]
    if isinstance(obj, (bytes, bytearray)):
        return obj.decode("utf-8", errors="replace")
    return str(obj)


def write_json(path: str, data: Dict[str, Any]) -> None:
    """将字典写入 JSON 文件，自动处理不可序列化类型。

    Args:
        path: 目标文件路径。
        data: 待写入的字典数据。
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(to_jsonable(data), ensure_ascii=False, indent=2), encoding="utf-8")


def kept_to_parallel(kept: List[TextBox]) -> Tuple[List[str], List[List[float]], List[float]]:
    """将 TextBox 列表拆为平行的 texts / boxes / scores 三列。

    Args:
        kept: 保留的 TextBox 列表。

    Returns:
        三元组 (texts, boxes_as_xyxy, scores)。
    """
    texts: List[str] = []
    boxes: List[List[float]] = []
    scores: List[float] = []
    for b in kept:
        x1, y1, x2, y2 = poly_to_xyxy(b.poly)
        texts.append(b.text)
        boxes.append([x1, y1, x2, y2])
        scores.append(float(b.rec_score))
    return texts, boxes, scores
