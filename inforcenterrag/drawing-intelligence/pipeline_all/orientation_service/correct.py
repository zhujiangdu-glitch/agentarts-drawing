"""方向校正核心逻辑。"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

import numpy as np
from PIL import Image

from orientation_service.utils.logging_setup import ensure_logging_handlers

from orientation_service.constants import (
    CORRECTION_TRANSPOSE,
    DEG_TO_K,
    K_TO_DIR,
    LAYOUT_BOX_PAD_DEFAULT,
    VOTE_CLASSES_DEFAULT,
    VOTE_TOP_K_DEFAULT,
)
from orientation_service.layout_client import (
    LayoutClientError,
    detect_layout,
    detect_layout_upload,
)
from orientation_service.vote import (
    clamp_box,
    collect_vote_slices,
    image_size_from_layout,
    vote_by_pred_deg,
)

Image.MAX_IMAGE_PIXELS = None

logger = logging.getLogger(__name__)


def apply_rotation_correction(
    source_path: Path,
    output_path: Path,
    detected_rotation_deg: int,
) -> None:
    """将 detected_rotation_deg（顺时针偏转）校正为正向图并写入 output_path。"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(source_path) as im:
        im = im.convert("RGB")
        if detected_rotation_deg == 0:
            im.save(output_path)
            return
        name = CORRECTION_TRANSPOSE.get(detected_rotation_deg)
        if not name:
            raise ValueError(f"unsupported rotation deg: {detected_rotation_deg}")
        transpose = getattr(Image.Transpose, name)
        im.transpose(transpose).save(output_path)


def correct_orientation(
    image_path: str,
    output_dir: str | Path,
    *,
    layout_base_url: str,
    layout_conf: float = 0.5,
    layout_timeout_sec: int = 180,
    vote_top_k: int = VOTE_TOP_K_DEFAULT,
    vote_classes: Optional[List[str]] = None,
    layout_box_pad: int = LAYOUT_BOX_PAD_DEFAULT,
    paddle_device: Optional[str] = None,
    paddle_model_name: str = "PP-LCNet_x1_0_doc_ori",
    paddle_inference: str = "http",
    upright_filename: str = "page_upright.png",
    layout_mode: str = "path",
) -> Dict[str, Any]:
    """检测方向并写出校正图。

    返回 dict 含 detected_rotation_deg、upright_image_path、vote 详情等。
    """
    src = Path(image_path).expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(f"图像不存在: {src}")
    out_dir = Path(output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    upright_path = out_dir / upright_filename

    labels: Set[str] = {c.lower() for c in (vote_classes or VOTE_CLASSES_DEFAULT)}
    t0 = time.perf_counter()
    logger.info(
        "方向校正开始 image=%s layout_mode=%s vote_top_k=%d vote_classes=%s",
        src,
        layout_mode,
        vote_top_k,
        sorted(labels),
    )
    rec: Dict[str, Any] = {
        "source_image_path": str(src),
        "upright_image_path": str(upright_path),
        "detected_rotation_deg": 0,
        "correction_rotation_deg": 0,
        "correction_applied": False,
        "detected_dir": "上",
        "fallback": None,
        "n_table_note": 0,
        "n_used": 0,
        "vote_counts": {"0": 0, "90": 0, "180": 0, "270": 0},
        "tie_break": False,
        "slices": [],
        "error": None,
        "elapsed_sec": None,
    }

    try:
        with Image.open(src) as im:
            img_w, img_h = im.size

        if layout_mode == "upload":
            layout_resp = detect_layout_upload(
                str(src),
                base_url=layout_base_url,
                conf=layout_conf,
                timeout_sec=layout_timeout_sec,
            )
        else:
            layout_resp = detect_layout(
                str(src),
                base_url=layout_base_url,
                conf=layout_conf,
                timeout_sec=layout_timeout_sec,
            )
        img_w, img_h = image_size_from_layout(layout_resp, img_w, img_h)
        cands, n_tn = collect_vote_slices(layout_resp, img_w, img_h, top_k=vote_top_k, vote_labels=labels)
        rec["n_table_note"] = n_tn
        rec["n_used"] = len(cands)
        logger.info(
            "版面检测完成 image=%dx%d n_table_note=%d n_used=%d",
            img_w,
            img_h,
            n_tn,
            len(cands),
        )

        if n_tn == 0:
            rec["fallback"] = "no_note_or_table"
            rec["detected_rotation_deg"] = 0
            logger.info("无 table/note 区域，跳过投票 fallback=no_note_or_table")
        else:
            from pipeline_shared.ai_model_client import (
                AiModelClientError,
                orientation_classify_array,
            )

            ensure_logging_handlers()
            slice_preds: List[dict] = []
            with Image.open(src) as im:
                im = im.convert("RGB")
                for j, sl in enumerate(cands):
                    x1, y1, x2, y2 = clamp_box(sl["bbox"], im.size[0], im.size[1], layout_box_pad)
                    if x2 <= x1 or y2 <= y1:
                        logger.debug(
                            "跳过无效切片 i=%d label=%s bbox=%s",
                            j,
                            sl.get("label"),
                            sl.get("bbox"),
                        )
                        continue
                    crop = im.crop((x1, y1, x2, y2))
                    arr = np.asarray(crop)
                    try:
                        ori = orientation_classify_array(
                            arr,
                            base_url=layout_base_url,
                            timeout=layout_timeout_sec,
                        )
                    except AiModelClientError as exc:
                        raise LayoutClientError(str(exc)) from exc
                    pred_deg = ori.get("angle_deg")
                    score = ori.get("score")
                    slice_preds.append(
                        {
                            "i": j,
                            "label": sl["label"],
                            "area_ratio": sl["area_ratio"],
                            "bbox": [round(x, 1) for x in (x1, y1, x2, y2)],
                            "pred_deg": pred_deg,
                            "pred_dir": K_TO_DIR.get(DEG_TO_K.get(pred_deg, -1), ""),
                            "score": round(score, 4) if score is not None else None,
                        }
                    )
                    logger.debug(
                        "切片预测 i=%d label=%s pred_deg=%s score=%s area_ratio=%.4f",
                        j,
                        sl["label"],
                        pred_deg,
                        score,
                        sl.get("area_ratio") or 0.0,
                    )
            ensure_logging_handlers()
            rec["slices"] = slice_preds
            if not slice_preds:
                rec["fallback"] = "crop_empty"
                rec["detected_rotation_deg"] = 0
                logger.warning("有效切片为空 fallback=crop_empty")
            else:
                winner, vote_counts, tied = vote_by_pred_deg(slice_preds)
                rec["detected_rotation_deg"] = winner
                rec["vote_counts"] = vote_counts
                rec["tie_break"] = tied
                logger.info(
                    "投票完成 detected=%d° vote_counts=%s tie_break=%s n_slices=%d",
                    winner,
                    vote_counts,
                    tied,
                    len(slice_preds),
                )

        deg = int(rec["detected_rotation_deg"])
        rec["correction_rotation_deg"] = deg
        rec["detected_dir"] = K_TO_DIR.get(DEG_TO_K.get(deg, 0), "上")
        rec["correction_applied"] = deg != 0

        if deg == 0 and upright_path.is_file() and upright_path.resolve() != src.resolve():
            upright_path.unlink(missing_ok=True)
        apply_rotation_correction(src, upright_path, deg)
        rec["upright_image_path"] = str(upright_path)
    except LayoutClientError as e:
        rec["error"] = str(e)
        logger.error("方向校正失败（layout）image=%s error=%s", src, e)
        raise
    except Exception as e:
        rec["error"] = str(e)
        logger.exception("方向校正失败 image=%s", src)
        raise
    finally:
        rec["elapsed_sec"] = round(time.perf_counter() - t0, 4)
        logger.info(
            "方向校正结束 image=%s detected=%d° applied=%s fallback=%s elapsed_sec=%s",
            src,
            int(rec.get("detected_rotation_deg") or 0),
            bool(rec.get("correction_applied")),
            rec.get("fallback"),
            rec.get("elapsed_sec"),
        )

    return rec


def write_orientation_artifact(output_dir: Path, result: Dict[str, Any]) -> Path:
    """将校正结果写入 orientation.json。"""
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / "orientation.json"
    path.write_text(
        __import__("json").dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return path
