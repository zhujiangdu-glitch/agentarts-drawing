"""OCR 模块对外服务 API。

职责：
- 调 AI 模型服务做标注 OCR 推理
- 对外提供 ``run_raw``（仅推理）与 ``run``（推理 + 后处理）两个入口
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from dimension_service.schemas import OcrPipelineResult, OcrRawResult, OcrRow

from .config import OcrEngineConfig, build_ocr_engine_config
from .postprocess import postprocess_ocr_results

logger = logging.getLogger(__name__)


class OcrEngine:
    """OCR 远程推理 + 本进程后处理。"""

    def __init__(self, config: OcrEngineConfig, engine: Optional[Any] = None) -> None:
        self.config = config
        self._engine = engine

    @classmethod
    def from_yaml_section(cls, raw: Dict[str, Any], engine: Optional[Any] = None) -> "OcrEngine":
        return cls(build_ocr_engine_config(raw), engine=engine)

    def _run_raw_http(self, image_path: str, *, save_dir: Optional[str] = None) -> OcrRawResult:
        from pipeline_shared.ai_model_client import (
            load_ai_model_service_url,
            ocr_dimension_recognize,
        )

        base = self.config.api_base_url or load_ai_model_service_url()
        t0 = time.perf_counter()
        items = ocr_dimension_recognize(
            image_path, base_url=base, timeout=self.config.timeout_sec
        )
        elapsed = time.perf_counter() - t0
        texts = [str(it.get("text") or "") for it in items]
        scores = [float(it.get("score") or 0.0) for it in items]
        boxes: List[Tuple[float, float, float, float]] = []
        for it in items:
            bbox = it.get("bbox") or []
            if len(bbox) >= 4:
                boxes.append((float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])))
            else:
                boxes.append((0.0, 0.0, 0.0, 0.0))
        stats: Dict[str, Any] = {
            "mode": "remote",
            "engine": "ai-model-service",
            "elapsed_sec": elapsed,
            "count": len(texts),
        }
        logger.info("OCR 远程推理完成: %.2fs, boxes=%d", elapsed, len(texts))
        if self.config.save_intermediate and save_dir:
            os.makedirs(save_dir, exist_ok=True)
            stem = Path(image_path).stem
            slide_json = os.path.join(save_dir, f"{stem}_ocr_slide_merged.json")
            payload: Dict[str, Any] = {
                "input_path": image_path,
                "rec_texts": texts,
                "rec_boxes": [list(b) for b in boxes],
                "rec_scores": scores,
                "note": "ai-model-service dimension OCR，postprocess 前",
                "pipeline_stats": stats,
            }
            with open(slide_json, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
        return OcrRawResult(texts=texts, boxes=boxes, scores=scores, stats=stats)

    def run_raw(
        self,
        image_path: str,
        *,
        save_dir: Optional[str] = None,
    ) -> OcrRawResult:
        """仅执行 OCR 推理，不做后处理。"""
        if self._engine is not None:
            raise RuntimeError("本进程不再加载 PaddleOCR；请走 AI 模型服务 HTTP")
        if not Path(image_path).is_file():
            raise FileNotFoundError(image_path)
        return self._run_raw_http(image_path, save_dir=save_dir)

    def run(
        self,
        image_path: str,
        *,
        postprocess_cfg: Optional[Dict[str, Any]] = None,
        save_dir: Optional[str] = None,
    ) -> OcrPipelineResult:
        """OCR 推理 + 后处理（文本纠错、伪影过滤、重叠/嵌套去重）。"""
        raw = self.run_raw(image_path, save_dir=save_dir)
        row_dicts, report = postprocess_ocr_results(
            raw.texts,
            [list(b) for b in raw.boxes],
            raw.scores,
            postprocess_cfg or {},
        )
        rows = [OcrRow.from_dict(r) for r in row_dicts]
        return OcrPipelineResult(raw=raw, rows=rows, postprocess_report=report)
