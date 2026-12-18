from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from creat_md.section_parse import (
    SectionInfo,
    normalize_title_ocr_text,
    parse_section_title,
    title_ocr_needs_vlm,
)
from creat_md.vlm_client import get_vlm

logger = logging.getLogger(__name__)

TITLE_CROP_PAD = 12
# 仅对极矮标题条放大；过高阈值 + 强制 2x 会弄丢行首编号（见 GBT 14665 t_p009_00 等）
TITLE_OCR_TARGET_HEIGHT = 36
TITLE_OCR_UPSCALE_BELOW = 28
TITLE_OCR_MIN_CONF = 0.5
TITLE_VLM_PROMPT = (
    "这是文档中的一个标题行。请只输出标题的原文一行，不要解释、不要标点补充。"
)
# 与 paddleocr_demo.py 一致：轻量 mobile 检测/识别，关闭文档矫正与行方向分类
PADDLE_DET_MODEL = "PP-OCRv5_mobile_det"
PADDLE_REC_MODEL = "PP-OCRv5_mobile_rec"


def _get_ocr_engine(use_cuda: bool = True):
    """标题行走 AI 模型服务文本 OCR；use_cuda 仅兼容旧签名。"""
    del use_cuda
    try:
        _pipeline_all = Path(__file__).resolve().parents[3]
        if str(_pipeline_all) not in __import__("sys").path:
            __import__("sys").path.insert(0, str(_pipeline_all))
        from pipeline_shared.ai_model_client import RemoteTextOcrEngine

        logger.info("标题识别走 AI 模型服务文本 OCR")
        return ("paddle", RemoteTextOcrEngine())
    except Exception:
        logger.exception("无法创建远程标题 OCR 客户端")
        raise


def crop_title_region(
    page_bgr: np.ndarray,
    box: list[int],
    *,
    pad: int = TITLE_CROP_PAD,
) -> np.ndarray:
    h, w = page_bgr.shape[:2]
    x1 = max(0, box[0] - pad)
    y1 = max(0, box[1] - pad)
    x2 = min(w, box[2] + pad)
    y2 = min(h, box[3] + pad)
    if x2 <= x1 or y2 <= y1:
        return page_bgr[0:0, 0:0]
    return page_bgr[y1:y2, x1:x2]


def _prepare_crop_for_ocr(crop_bgr: np.ndarray) -> np.ndarray:
    """仅放大极矮裁剪图；demo 在 ~45px 原图上识别正常，盲目 2x 会导致漏检编号。"""
    if crop_bgr.size == 0:
        return crop_bgr
    h, w = crop_bgr.shape[:2]
    if h >= TITLE_OCR_UPSCALE_BELOW:
        return crop_bgr
    scale = min(TITLE_OCR_TARGET_HEIGHT / max(h, 1), 3.0)
    if scale <= 1.05:
        return crop_bgr
    crop_bgr = cv2.resize(
        crop_bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC,
    )
    return crop_bgr


def _parse_paddle_predict_result(result: Any) -> tuple[str, float]:
    if not result:
        return "", 0.0
    page = result[0] if isinstance(result, list) else result
    if isinstance(page, dict):
        texts = page.get("rec_texts") or []
        scores = page.get("rec_scores") or []
        lines = [str(t).strip() for t in texts if str(t).strip()]
        sc = [float(s) for s in scores] if scores else []
        text = " ".join(lines).strip()
        conf = sum(sc) / len(sc) if sc else (0.85 if text else 0.0)
        return text, conf
    return "", 0.0


def ocr_title_image(crop_bgr: np.ndarray, ocr_engine: Any) -> tuple[str, float]:
    if crop_bgr.size == 0:
        return "", 0.0

    crop_bgr = _prepare_crop_for_ocr(crop_bgr)
    backend, engine = ocr_engine if isinstance(ocr_engine, tuple) else ("rapid", ocr_engine)

    if backend == "rapid":
        result = engine(crop_bgr)
        if not result or result[0] is None:
            return "", 0.0
        lines: list[str] = []
        scores: list[float] = []
        for item in result[0]:
            if len(item) >= 3:
                lines.append(str(item[1]).strip())
                try:
                    scores.append(float(item[2]))
                except (TypeError, ValueError):
                    scores.append(0.0)
        text = " ".join(lines).strip()
        conf = sum(scores) / len(scores) if scores else 0.0
        return text, conf

    # PaddleOCR 3.x
    result = engine.predict(crop_bgr)
    return _parse_paddle_predict_result(result)


def vlm_read_title(crop_path: Path, *, timeout: int = 60) -> str:
    vlm = get_vlm()
    raw = vlm.call_vlm_with_prompt(TITLE_VLM_PROMPT, crop_path, timeout=timeout)
    if raw == vlm.VLM_FAILURE_PLACEHOLDER:
        return ""
    return (raw or "").strip().split("\n")[0].strip()


def recognize_title(
    crop_bgr: np.ndarray,
    *,
    ocr_engine: Any,
    work_dir: Path | None = None,
    title_id: str = "",
    use_vlm_fallback: bool = True,
    vlm_timeout: int = 60,
) -> dict[str, Any]:
    raw_text, conf = ocr_title_image(crop_bgr, ocr_engine)
    source = "ocr"
    normed = normalize_title_ocr_text(raw_text)
    if normed != raw_text:
        logger.debug("标题 OCR 规范化: %r -> %r", raw_text, normed)
        raw_text = normed

    need_vlm = (
        not raw_text
        or conf < TITLE_OCR_MIN_CONF
        or title_ocr_needs_vlm(raw_text)
    )
    if use_vlm_fallback and need_vlm:
        if work_dir is not None and title_id:
            work_dir.mkdir(parents=True, exist_ok=True)
            tmp = work_dir / f"{title_id}_title.jpg"
            cv2.imwrite(str(tmp), crop_bgr)
            vlm_text = vlm_read_title(tmp, timeout=vlm_timeout)
            if vlm_text:
                raw_text = vlm_text
                source = "vlm"
                conf = 1.0

    if not raw_text and not use_vlm_fallback:
        raw_text = ""
        source = "empty"

    info: SectionInfo = parse_section_title(raw_text)
    return {
        "raw_text": raw_text,
        "ocr_confidence": round(conf, 4),
        "recognize_source": source,
        "section_key": info.section_key,
        "section_depth": info.section_depth,
        "title_only": info.title_only,
        "parse_method": info.parse_method,
    }
