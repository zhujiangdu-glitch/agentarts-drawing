"""尺寸识别全流程编排。

串联版面检测 → 符号检测 → OCR/VLM 并行 → 结果合并 → 导出，
是 CLI 与 HTTP API 的核心执行入口。
"""

from __future__ import annotations

import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from dimension_service.config import (
    PipelineConfig,
    build_layout_detection_config,
    build_ocr_postprocess_config,
    build_symbol_detection_config,
)
from dimension_service.modules.layout_detection import run_layout_detection
from dimension_service.modules.ocr import OcrEngine, build_ocr_engine_config
from dimension_service.modules.ocr.postprocess import save_ocr_postprocess_log
from dimension_service.modules.result_export import (
    build_export_rows,
    draw_sorted_boxes,
    merge_sources,
    save_export_csv,
    save_merged_json,
)
from dimension_service.modules.symbol_detection import run_symbol_detection
from dimension_service.modules.vlm import VlmClient
from dimension_service.utils.logging_setup import ensure_logging_handlers
from dimension_service.utils.pdf_convert import is_pdf_path

logger = logging.getLogger(__name__)


@dataclass
class PipelineResult:
    """Pipeline 单次运行的完整输出。

    Attributes:
        image_path: 输入原图绝对路径。
        output_dir: 本次运行输出目录绝对路径。
        layout_dets: 版面检测框列表。
        masked_path: ROI 外涂白后的掩码图路径。
        merged: 合并后的结构化结果（VLM + OCR 源数据）。
        export_rows: 面向导出的扁平行列表（含区域归属、序号等）。
        artifact_paths: 各产出文件路径映射（键如 masked、export_csv、export_viz）。
        elapsed_sec: 全流程墙钟耗时（秒）。
    """

    image_path: str
    output_dir: str
    layout_dets: List[Dict[str, Any]]
    masked_path: str
    merged: Dict[str, Any]
    export_rows: List[Dict[str, Any]]
    artifact_paths: Dict[str, str] = field(default_factory=dict)
    elapsed_sec: float = 0.0


class DimensionExtractionPipeline:
    """工程图纸尺寸识别端到端 Pipeline。

    持有 OCR 引擎与（惰性初始化的）VLM 客户端，``run`` 方法按固定阶段编排各能力模块。

    Args:
        config: 已加载的 PipelineConfig。
        ocr_engine: 可选，注入自定义 OCR 引擎（测试或复用场景）。
        vlm_client: 可选，注入自定义 VLM 客户端。
    """

    def __init__(
        self,
        config: PipelineConfig,
        *,
        ocr_engine: Optional[OcrEngine] = None,
        vlm_client: Optional[VlmClient] = None,
    ) -> None:
        self.config = config
        self._ocr = ocr_engine or OcrEngine(build_ocr_engine_config(config.raw))
        self._vlm = vlm_client

    def _get_vlm(self) -> VlmClient:
        """惰性创建 VLM 客户端，避免未使用 VLM 时建立 HTTP 连接。

        Returns:
            已初始化的 VlmClient 实例。
        """
        if self._vlm is None:
            self._vlm = VlmClient(self.config)
        return self._vlm

    def run(
        self,
        image_path: str,
        output_dir: str,
        *,
        save_artifacts: bool = True,
    ) -> PipelineResult:
        """对单张工程图执行完整尺寸识别流程。

        Args:
            image_path: 输入图片路径。
            output_dir: 输出目录；不存在时自动创建。
            save_artifacts: 是否落盘中间产物与导出文件（JSON、CSV、可视化图等）。

        Returns:
            PipelineResult，含合并结果、导出行与各 artifact 路径。
        """
        ensure_logging_handlers()
        t_all = time.perf_counter()
        image_path = str(Path(image_path).expanduser().resolve())
        output_dir = str(Path(output_dir).expanduser().resolve())
        os.makedirs(output_dir, exist_ok=True)

        if is_pdf_path(image_path):
            raise ValueError(
                f"Pipeline 不接受 PDF 直接输入: {image_path}。"
                "PDF 须先经 pdf_to_images 转为 PNG（API 层会自动处理；请确认服务已重启到最新代码）。"
            )

        stem = Path(image_path).stem

        # ------------------------------------------------------------------
        # 阶段 1：版面检测 — RT-DETR 检测版面区域，ROI 外涂白生成掩码图
        # ------------------------------------------------------------------
        layout_cfg = build_layout_detection_config(self.config)
        viz_cfg = layout_cfg.get("visualization") or {}
        masked_path = os.path.join(output_dir, f"{stem}_masked.png")
        save_bbox_path = (
            os.path.join(output_dir, f"{stem}_layout_bbox.png")
            if viz_cfg.get("save_bbox")
            else None
        )
        save_layout_json_path = (
            os.path.join(output_dir, f"{stem}_layout_dets.json")
            if viz_cfg.get("save_json")
            else None
        )

        logger.info("版面检测开始: %s", image_path)
        layout_res = run_layout_detection(
            image_path,
            layout_cfg,
            save_masked_path=masked_path,
            save_bbox_path=save_bbox_path,
            save_layout_json_path=save_layout_json_path,
        )
        logger.info("版面检测完成: %.2fs", layout_res.elapsed_sec)

        # ------------------------------------------------------------------
        # 阶段 2：特殊符号检测 — 在掩码图上 YOLO 检测符号并生成 VLM 裁剪任务
        # ------------------------------------------------------------------
        symbol_cfg = build_symbol_detection_config(self.config)
        sym_viz = symbol_cfg.get("visualization") or {}
        yolo_bbox_path = (
            os.path.join(output_dir, f"{stem}_yolo_symbols.png")
            if sym_viz.get("save_bbox")
            else None
        )
        yolo_json_path = (
            os.path.join(output_dir, f"{stem}_yolo_dets.json")
            if sym_viz.get("save_json")
            else None
        )

        symbol_res = run_symbol_detection(
            masked_path,
            layout_res.masked_image,
            output_dir,
            symbol_cfg,
            save_bbox_path=yolo_bbox_path,
            save_json_path=yolo_json_path,
            pipeline_config=self.config,
        )
        logger.info(
            "特殊符号检测完成: %.2fs, boxes=%d",
            symbol_res.elapsed_sec,
            len(symbol_res.detections),
        )

        timing_json_path = os.path.join(output_dir, f"{stem}_vlm_timing.json")
        vlm_results_path = os.path.join(output_dir, f"{stem}_vlm_results.json")
        pp_cfg = build_ocr_postprocess_config(self.config)
        save_pp_log = bool((pp_cfg.get("debug") or {}).get("save_postprocess_log"))

        # ------------------------------------------------------------------
        # 阶段 3：OCR + VLM 并行 — 掩码图 OCR 与符号裁剪 VLM 识别同时进行
        # ------------------------------------------------------------------
        t_parallel = time.perf_counter()
        with ThreadPoolExecutor(max_workers=2) as ex:
            fut_ocr = ex.submit(
                self._ocr.run,
                masked_path,
                postprocess_cfg=pp_cfg,
                save_dir=output_dir if save_artifacts else None,
            )
            fut_vlm = ex.submit(
                self._get_vlm().recognize_batch,
                symbol_res.vlm_jobs,
                timing_json_path=timing_json_path if save_artifacts else None,
                results_json_path=vlm_results_path if save_artifacts else None,
            )
            ocr_result = fut_ocr.result()
            vlm_results = fut_vlm.result()
        ensure_logging_handlers()
        logger.info("OCR+VLM 并行 wall: %.2fs", time.perf_counter() - t_parallel)

        if save_artifacts and save_pp_log:
            log_path = save_ocr_postprocess_log(
                ocr_result.postprocess_report, output_dir, stem, save=True
            )
            if log_path:
                logger.info("OCR 后处理日志: %s", log_path)

        # ------------------------------------------------------------------
        # 阶段 4：结果合并 — 按重叠规则融合 VLM 与 OCR 源，去除冗余 OCR 行
        # ------------------------------------------------------------------
        ocr_row_dicts = [r.to_dict() for r in ocr_result.rows]
        merged = merge_sources(
            vlm_results,
            ocr_row_dicts,
            ocr_filter_overlap_ratio=self.config.ocr_filter_overlap_ratio,
            yolo_filter_overlap_ratio=self.config.yolo_filter_overlap_ratio,
        )

        artifact_paths: Dict[str, str] = dict(layout_res.viz_paths)
        artifact_paths["masked"] = layout_res.masked_path
        artifact_paths.update(symbol_res.viz_paths)

        if save_artifacts:
            merged_path = os.path.join(output_dir, f"{stem}_merged.json")
            save_merged_json(merged, merged_path)
            artifact_paths["merged_json"] = merged_path

        # ------------------------------------------------------------------
        # 阶段 5：结果导出 — 构建导出行、写 CSV、绘制排序框可视化
        # ------------------------------------------------------------------
        export_rows = build_export_rows(merged, layout_res.layout_dets, self.config)

        if save_artifacts:
            csv_path = os.path.join(output_dir, f"{stem}_export.csv")
            viz_path = os.path.join(output_dir, f"{stem}_viz.png")
            save_export_csv(export_rows, csv_path)
            draw_sorted_boxes(
                masked_path,
                export_rows,
                viz_path,
                line_width=self.config.viz_sorted_boxes_line_width,
                font_size=self.config.viz_index_font_size,
            )
            artifact_paths["export_csv"] = csv_path
            artifact_paths["export_viz"] = viz_path
            if save_artifacts:
                artifact_paths["vlm_timing"] = timing_json_path
                artifact_paths["vlm_results"] = vlm_results_path

        elapsed = time.perf_counter() - t_all
        logger.info("Pipeline 完成: %.2fs", elapsed)

        return PipelineResult(
            image_path=image_path,
            output_dir=output_dir,
            layout_dets=layout_res.layout_dets,
            masked_path=masked_path,
            merged=merged,
            export_rows=export_rows,
            artifact_paths=artifact_paths,
            elapsed_sec=elapsed,
        )
