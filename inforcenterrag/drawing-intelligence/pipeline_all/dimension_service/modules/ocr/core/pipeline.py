"""滑动 + 双视角 OCR 编排模块。

职责：
- 串联原图滑动 OCR、旋转图滑动 OCR、双视角合并与边界过滤
- 可选写出各阶段中间产物（JSON / 可视化 / 统计）

在 pipeline 中的位置：
- 被 ``wrapper.PaddleOcrEngine.run_pipeline`` 调用，是 OCR 推理的核心编排层
- 上游：BGR 图像 + PaddleOCR 实例
- 下游：``PipelineResult`` → ``engine.OcrEngine`` → 后处理

输入输出：
- 输入：img_bgr、input_path、paddle 实例、SlideConfig、DualViewConfig、可选 ArtifactPaths
- 输出：``PipelineResult``（含 texts / boxes / scores / kept_boxes / stats）
"""
from __future__ import annotations

from typing import Any, List, Optional, Tuple

import cv2
import numpy as np

from .artifacts import (
    kept_to_parallel,
    save_official_vis,
    textboxes_to_res_dict,
    write_json,
)
from .dual_view import merge_orig_rot_by_rec_score
from .geometry import filter_boxes_in_bounds
from .sliding import run_sliding_ocr_on_image
from .types import ArtifactPaths, DualViewConfig, PipelineResult, SlideConfig, TextBox


def run_sliding_dual_view_pipeline(
    img_bgr: np.ndarray,
    input_path: str,
    paddle: Any,
    *,
    slide: SlideConfig,
    dual: DualViewConfig,
    artifacts: Optional[ArtifactPaths] = None,
) -> PipelineResult:
    """执行完整的滑动 + 双视角 OCR pipeline。

    流程：原图滑动 OCR →（可选）旋转整图滑动 OCR → 双视角合并 → 边界过滤 → 产物写出。

    Args:
        img_bgr: BGR 格式输入图像。
        input_path: 输入图像路径标识。
        paddle: PaddleOCR 实例。
        slide: 滑动切分配置。
        dual: 双视角合并配置。
        artifacts: 可选的中间产物保存路径集合。

    Returns:
        含最终 texts / boxes / scores 及统计信息的 ``PipelineResult``。
    """
    h, w = img_bgr.shape[:2]

    # ---------- 原图滑动 OCR ----------
    merged_orig, all_orig, template_orig_page, orig_tiles, orig_slide_stats = run_sliding_ocr_on_image(
        paddle, img_bgr, slide, "orig"
    )
    merged_orig = filter_boxes_in_bounds(merged_orig, w, h)

    # ---------- 旋转图滑动 OCR ----------
    merged_rot_native: List[TextBox] = []
    all_rot_native: List[TextBox] = []
    rot_tiles: List[Tuple[int, int, int, int]] = []
    template_rot_page: Any = None
    rot_full_bgr: Optional[np.ndarray] = None
    rot_slide_stats: dict = {}

    if dual.enabled:
        rot_full_bgr = cv2.rotate(img_bgr, cv2.ROTATE_90_CLOCKWISE)
        rh, rw = rot_full_bgr.shape[:2]
        merged_rot_native, all_rot_native, template_rot_page, rot_tiles, rot_slide_stats = run_sliding_ocr_on_image(
            paddle, rot_full_bgr, slide, "rot"
        )
        merged_rot_native = filter_boxes_in_bounds(merged_rot_native, rw, rh)

    # ---------- 双视角合并 ----------
    data_orig = textboxes_to_res_dict(merged_orig, input_path)
    if dual.enabled:
        data_rot = textboxes_to_res_dict(merged_rot_native, input_path + "#rot")
        kept, dual_stats = merge_orig_rot_by_rec_score(
            data_orig,
            data_rot,
            H_orig=h,
            large_pad=dual.large_pad,
            cover_frac=dual.cover_frac,
            min_contained=dual.min_contained,
            rec_high=dual.rec_high,
            iou_thresh=dual.iou_thresh,
        )
    else:
        kept = merged_orig
        dual_stats = {"skipped": True}

    kept = filter_boxes_in_bounds(kept, w, h)

    texts, boxes, scores = kept_to_parallel(kept)
    stats: dict = {
        "input_path": input_path,
        "image_size": [w, h],
        "pipeline_mode": "dual_path_rotate_then_slide" if dual.enabled else "orig_slide_only",
        "n_orig_tiles": len(orig_tiles),
        "orig_tiles": [[x0, y0, x1, y1] for x0, y0, x1, y1 in orig_tiles],
        "n_rot_tiles": len(rot_tiles),
        "rot_tiles": [[x0, y0, x1, y1] for x0, y0, x1, y1 in rot_tiles],
        "n_orig_raw": len(all_orig),
        "n_rot_native_raw": len(all_rot_native),
        "n_orig_after_slide_merge": len(merged_orig),
        "n_rot_after_slide_merge": len(merged_rot_native),
        "orig_slide_merge": orig_slide_stats,
        "rot_slide_merge": rot_slide_stats,
        "dual_merge": dual_stats,
        "kept_total": len(kept),
    }

    # ---------- 中间产物写出 ----------
    if artifacts is not None:
        if artifacts.orig_json:
            write_json(artifacts.orig_json, data_orig)
        if artifacts.orig_vis:
            save_official_vis(
                img_bgr, merged_orig, input_path, artifacts.orig_vis, template_orig_page
            )
        if dual.enabled and artifacts.rot_json:
            write_json(artifacts.rot_json, data_rot)
        if dual.enabled and artifacts.rot_vis and rot_full_bgr is not None:
            save_official_vis(
                rot_full_bgr,
                merged_rot_native,
                input_path + "#rot",
                artifacts.rot_vis,
                template_rot_page,
            )
        if artifacts.merged_json:
            write_json(artifacts.merged_json, textboxes_to_res_dict(kept, input_path))
        if artifacts.merged_vis:
            save_official_vis(img_bgr, kept, input_path, artifacts.merged_vis, template_orig_page)
        if artifacts.pipeline_stats_json:
            write_json(artifacts.pipeline_stats_json, stats)

    return PipelineResult(texts=texts, boxes=boxes, scores=scores, kept_boxes=kept, stats=stats)
