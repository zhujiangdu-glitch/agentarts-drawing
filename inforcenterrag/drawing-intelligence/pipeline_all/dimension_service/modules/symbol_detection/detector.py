"""特殊符号检测 + 裁剪（供 VLM）。

职责：
    调 AI 模型服务对遮罩图做符号检测（滑窗在算力仓）。
    将检测框裁剪为 PNG 并封装为 VlmJob 列表；可选输出 bbox 可视化与 JSON 检测结果。

在 pipeline 中的位置：
    接收 layout_detection 产出的 masked 图，输出 vlm_jobs 供 VlmClient 批量识别。
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

import cv2
from PIL import Image

from dimension_service.schemas import VlmJob
from dimension_service.utils.detection import ultra_result_to_detections

from .viz import plot_detection_boxes

ImageInput = Union[str, Path]

logger = logging.getLogger("dimension_service.pipeline.dimension_pipeline")


@dataclass
class SymbolDetectionResult:
    """特殊符号检测阶段的完整输出。

    Attributes:
        detections: 标准化检测列表，每项含 xyxy、class_name、confidence 等。
        vlm_jobs: 按检测框裁剪后构造的 VLM 任务列表。
        predict_result: Ultralytics 原始预测结果对象（Paddle/D-FINE 路径为 None）。
        viz_paths: 可视化产物路径字典（bbox / json 等）。
        elapsed_sec: 本阶段总耗时（秒）。
    """

    detections: List[Dict[str, Any]]
    vlm_jobs: List[VlmJob]
    predict_result: Any = None
    viz_paths: Dict[str, str] = field(default_factory=dict)
    elapsed_sec: float = 0.0


def _parse_slice_cfg(raw: Dict[str, Any]) -> Dict[str, Any]:
    s = dict(raw or {})
    return {
        "enabled": bool(s.get("enabled", False)),
        "tile_size": int(s.get("tile_size", 1280)),
        "overlap": float(s.get("overlap", 0.25)),
    }


def _parse_merge_cfg(raw: Dict[str, Any]) -> Dict[str, Any]:
    m = dict(raw or {})
    return {
        "iou_thresh": float(m.get("iou_thresh", 0.5)),
        "contain_thresh": float(m.get("contain_thresh", 0.85)),
        "class_agnostic": bool(m.get("class_agnostic", True)),
        "edge_margin": float(m.get("edge_margin", 0.0)),
        "edge_weight": float(m.get("edge_weight", 1.0)),
    }


def _is_dfine_weights(path: str) -> bool:
    name = Path(path).name.lower()
    return name.endswith(".pth") or name.endswith(".pth.enc") or ".pth." in name


def _imread_bgr(path: str):
    arr = cv2.imread(path, cv2.IMREAD_COLOR)
    if arr is None:
        raise FileNotFoundError(f"无法读取图像: {path}")
    return arr


class SymbolDetector:
    """特殊符号检测器：D-FINE 自带滑窗，或 YOLO 整图/外挂切分。"""

    def __init__(self, config: Dict[str, Any], model: Optional[Any] = None) -> None:
        """初始化检测器。

        Args:
            config: symbol_detection 配置节，含 weights、conf、infer_imgsz、visualization。
            model: 可选预加载实例，用于测试或复用权重。
        """
        self._cfg = {
            "weights": str(config.get("weights") or ""),
            "conf": float(config.get("conf", 0.25)),
            "infer_imgsz": int(config.get("infer_imgsz", 1280)),
            "slice": _parse_slice_cfg(config.get("slice")),
            "merge": _parse_merge_cfg(config.get("merge")),
            "visualization": dict(config.get("visualization") or {}),
            "precision": str(config.get("precision") or "fp16").strip().lower(),
            "batch_size": int(config.get("batch_size") or 4),
        }
        self._model = model
        self._api_base_url = str(config.get("api_base_url") or "").strip()
        self._timeout_sec = int(config.get("timeout_sec") or 180)
        self._use_http = model is None

    @property
    def model(self) -> Any:
        if self._model is not None:
            return self._model
        raise RuntimeError("符号检测已迁到 AI 模型服务，本进程不再加载 GPU 模型")

    def detect_on_image(self, image_path: ImageInput) -> List[Dict[str, Any]]:
        """对单张图片执行推理，返回统一格式的检测列表（整图坐标）。"""
        path = str(Path(image_path).expanduser().resolve())
        if self._model is not None:
            if hasattr(self._model, "detect"):
                return self._model.detect(path)
            names = getattr(self._model, "names", None) or {}
            r = self._model.predict(
                source=path,
                imgsz=self._cfg["infer_imgsz"],
                conf=self._cfg["conf"],
                verbose=False,
            )[0]
            return ultra_result_to_detections(r, names)
        from pipeline_shared.ai_model_client import (
            detections_from_response,
            drawing_symbol_detect,
            load_ai_model_service_url,
        )

        base = self._api_base_url or load_ai_model_service_url()
        data = drawing_symbol_detect(
            path,
            base_url=base,
            conf=self._cfg["conf"],
            timeout=self._timeout_sec,
        )
        return detections_from_response(data)

    def build_vlm_jobs(
        self,
        image: Image.Image,
        detections: List[Dict[str, Any]],
        crop_dir: str,
    ) -> List[VlmJob]:
        """根据检测框从工作图上裁剪局部区域，构造 VlmJob 列表。

        裁剪坐标会钳制到图像边界，无效框（宽或高 ≤ 0）跳过。

        Args:
            image: 用于裁剪的 PIL 图像（通常为 masked 工作图）。
            detections: YOLO 检测结果列表。
            crop_dir: 裁剪图保存目录，不存在时自动创建。

        Returns:
            与有效检测框一一对应的 VlmJob 列表。
        """
        iw, ih = image.size
        jobs: List[VlmJob] = []
        Path(crop_dir).mkdir(parents=True, exist_ok=True)
        for i, det in enumerate(detections):
            x1, y1, x2, y2 = det["xyxy"]
            x1, y1 = max(0, int(round(x1))), max(0, int(round(y1)))
            x2, y2 = min(iw, int(round(x2))), min(ih, int(round(y2)))
            if x2 <= x1 or y2 <= y1:
                continue
            crop = image.crop((x1, y1, x2, y2))
            cls_safe = str(det.get("class_name", "unk")).replace("/", "_")
            crop_name = f"{i:03d}_{cls_safe}.png"
            crop_path = str(Path(crop_dir) / crop_name)
            crop.save(crop_path, format="PNG")
            jobs.append(
                VlmJob(
                    index=i,
                    crop_path=crop_path,
                    crop_name=crop_name,
                    det=det,
                    xyxy=[float(x1), float(y1), float(x2), float(y2)],
                )
            )
        return jobs

    def run(
        self,
        masked_image_path: ImageInput,
        working_image: Image.Image,
        crop_dir: str,
        *,
        save_bbox_path: Optional[str] = None,
        save_json_path: Optional[str] = None,
        visualization: Optional[Dict[str, Any]] = None,
    ) -> SymbolDetectionResult:
        """执行检测、裁剪与可选可视化的完整流程。

        Args:
            masked_image_path: YOLO 推理用的遮罩图路径。
            working_image: 裁剪用的 PIL 图像（与 masked 图同尺寸）。
            crop_dir: 裁剪图输出目录。
            save_bbox_path: 可选，检测框可视化图保存路径；非空则落盘（与实例 viz.save_bbox 无关）。
            save_json_path: 可选，检测结果 JSON 保存路径；非空则落盘。
            visualization: 可选，本次调用的可视化样式（line_width/font_size 等）。

        Returns:
            含 detections、vlm_jobs 及可视化路径的 SymbolDetectionResult。
        """
        t0 = time.perf_counter()
        path = str(Path(masked_image_path).expanduser().resolve())
        detections = self.detect_on_image(path)
        vlm_jobs = self.build_vlm_jobs(working_image, detections, crop_dir)

        viz_paths: Dict[str, str] = {}
        viz = dict(self._cfg["visualization"])
        if visualization:
            viz.update(visualization)
        names: Dict[Any, Any] = {}
        if not self._use_http:
            names = getattr(self.model, "names", None) or {}

        if save_bbox_path:
            img_bgr = _imread_bgr(path)
            plot_detection_boxes(
                img_bgr,
                detections,
                names,
                save_bbox_path,
                line_width=int(viz.get("line_width", 2)),
                font_size=int(viz.get("font_size", 16)) if viz.get("font_size") else None,
            )
            viz_paths["bbox"] = save_bbox_path

        if save_json_path:
            Path(save_json_path).parent.mkdir(parents=True, exist_ok=True)
            Path(save_json_path).write_text(
                json.dumps(
                    {"image": path, "detections": detections},
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            viz_paths["json"] = save_json_path

        return SymbolDetectionResult(
            detections=detections,
            vlm_jobs=vlm_jobs,
            predict_result=None,
            viz_paths=viz_paths,
            elapsed_sec=time.perf_counter() - t0,
        )


def run_symbol_detection(
    masked_image_path: ImageInput,
    working_image: Image.Image,
    crop_dir: str,
    config: Dict[str, Any],
    *,
    save_bbox_path: Optional[str] = None,
    save_json_path: Optional[str] = None,
    model: Optional[Any] = None,
    pipeline_config: Any = None,
) -> SymbolDetectionResult:
    """特殊符号检测便捷入口函数。"""
    del pipeline_config
    return SymbolDetector(config, model=model).run(
        masked_image_path,
        working_image,
        crop_dir,
        save_bbox_path=save_bbox_path,
        save_json_path=save_json_path,
        visualization=dict(config.get("visualization") or {}),
    )
