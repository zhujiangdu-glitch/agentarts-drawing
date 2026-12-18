"""OCR 引擎配置构建模块。

职责：
- 定义 ``OcrEngineConfig`` 数据类，封装 PaddleOCR 模型参数与滑动/双视角子配置
- 从服务级 YAML 字典片段解析并生成运行时配置对象

在 pipeline 中的位置：
- 被 ``OcrEngine.from_yaml_section`` / ``PaddleOcrEngine`` 在推理前读取
- 不直接参与图像处理，仅向 ``core.pipeline`` 传递 ``SlideConfig`` / ``DualViewConfig``

输入输出：
- 输入：可选的顶层配置字典（键 ``ocr`` / ``sliding_ocr`` / ``dual_view_ocr``）
- 输出：``OcrEngineConfig`` 实例，可通过 ``paddle_kwargs()`` 传给 PaddleOCR

YAML 约定（检测 / 识别对称）：
- ``text_*_model_name``：PaddleOCR 模型族名称（架构标识）
- ``text_*_model_id``：AI 模型服务 ``model_weights/registry.yaml`` 中的 id；HTTP 模式不在本仓解析目录
- ``text_*_model_version``：可选，钉死 registry 版本；省略则用 ``active``
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from .core.types import DualViewConfig, SlideConfig, SlideNestedMergeConfig


def _is_empty_config_value(raw: Any) -> bool:
    s = str(raw or "").strip()
    return not s or s.lower() in ("null", "none", "~")


def _resolve_paddle_model_dir(
    ocr: Dict[str, Any],
    *,
    model_id_key: str,
    model_version_key: str,
) -> str:
    """由 registry model_id 解析 Paddle 推理目录；HTTP / 空 id 均不读本仓权重。"""
    if _is_empty_config_value(ocr.get(model_id_key)):
        return ""
    if str(ocr.get("inference") or "http").strip().lower() == "http":
        return ""
    model_id = str(ocr.get(model_id_key) or "").strip()
    from pipeline_shared.model_registry import try_resolve_model_weights

    version_raw = ocr.get(model_version_key)
    version = None if _is_empty_config_value(version_raw) else str(version_raw).strip()
    path = try_resolve_model_weights(model_id, version=version)
    return str(path) if path else ""


@dataclass
class OcrEngineConfig:
    """OCR 引擎运行时配置。"""

    text_detection_model_name: str = "PP-OCRv5_mobile_det"
    text_recognition_model_name: str = "PP-OCRv5_mobile_rec"
    text_recognition_model_dir: str = ""  # 运行时：由 text_recognition_model_id 解析；空=官方
    text_detection_model_dir: str = ""  # 运行时：由 text_detection_model_id 解析；空=官方
    use_doc_orientation_classify: bool = False
    use_doc_unwarping: bool = False
    use_textline_orientation: bool = False
    device: str = "gpu"
    text_det_thresh: float = 0.3
    text_det_box_thresh: float = 0.6
    text_rec_score_thresh: float = 0.5
    save_intermediate: bool = False
    inference: str = "http"
    api_base_url: str = ""
    timeout_sec: int = 180
    slide: SlideConfig = field(default_factory=SlideConfig)
    dual: DualViewConfig = field(default_factory=DualViewConfig)

    def paddle_kwargs(self) -> Dict[str, Any]:
        """生成传给 ``PaddleOCR`` 构造函数的参数字典。"""
        kw: Dict[str, Any] = {
            "text_detection_model_name": self.text_detection_model_name,
            "text_recognition_model_name": self.text_recognition_model_name,
            "use_doc_orientation_classify": self.use_doc_orientation_classify,
            "use_doc_unwarping": self.use_doc_unwarping,
            "use_textline_orientation": self.use_textline_orientation,
            "device": self.device,
            "text_det_thresh": self.text_det_thresh,
            "text_det_box_thresh": self.text_det_box_thresh,
            "text_rec_score_thresh": self.text_rec_score_thresh,
        }
        if self.text_recognition_model_dir:
            kw["text_recognition_model_dir"] = self.text_recognition_model_dir
        if self.text_detection_model_dir:
            kw["text_detection_model_dir"] = self.text_detection_model_dir
        return kw


def build_ocr_engine_config(raw: Optional[Dict[str, Any]] = None) -> OcrEngineConfig:
    """从服务配置字典构建 ``OcrEngineConfig``。"""
    data = raw or {}
    ocr = data.get("ocr") or {}
    slide = data.get("sliding_ocr") or {}
    dual = data.get("dual_view_ocr") or {}
    return OcrEngineConfig(
        text_detection_model_name=str(
            ocr.get("text_detection_model_name", "PP-OCRv5_mobile_det")
        ),
        text_recognition_model_name=str(
            ocr.get("text_recognition_model_name", "PP-OCRv5_mobile_rec")
        ),
        text_detection_model_dir=_resolve_paddle_model_dir(
            ocr,
            model_id_key="text_detection_model_id",
            model_version_key="text_detection_model_version",
        ),
        text_recognition_model_dir=_resolve_paddle_model_dir(
            ocr,
            model_id_key="text_recognition_model_id",
            model_version_key="text_recognition_model_version",
        ),
        use_doc_orientation_classify=bool(ocr.get("use_doc_orientation_classify", False)),
        use_doc_unwarping=bool(ocr.get("use_doc_unwarping", False)),
        use_textline_orientation=bool(ocr.get("use_textline_orientation", False)),
        device=str(ocr.get("device", "gpu")),
        text_det_thresh=float(ocr.get("text_det_thresh", 0.3)),
        text_det_box_thresh=float(ocr.get("text_det_box_thresh", 0.6)),
        text_rec_score_thresh=float(ocr.get("text_rec_score_thresh", 0.5)),
        save_intermediate=bool(ocr.get("save_intermediate", False)),
        inference=str(ocr.get("inference") or "http").strip().lower(),
        api_base_url=str(ocr.get("api_base_url") or "").strip().rstrip("/"),
        timeout_sec=int(ocr.get("timeout_sec") or 180),
        slide=SlideConfig(
            enabled=bool(slide.get("enabled", True)),
            max_length_thresh=int(slide.get("max_length_thresh", 2000)),
            clip_length=int(slide.get("clip_length", 2000)),
            overlap=float(slide.get("overlap", 0.1)),
            iou_merge_thresh=float(slide.get("iou_merge_thresh", 0.65)),
            nested_merge=SlideNestedMergeConfig(
                enabled=bool((slide.get("nested_merge") or {}).get("enabled", True)),
                cover_frac=float((slide.get("nested_merge") or {}).get("cover_frac", 0.72)),
                min_area_ratio=float((slide.get("nested_merge") or {}).get("min_area_ratio", 1.3)),
                large_pad=float((slide.get("nested_merge") or {}).get("large_pad", 4.0)),
                edge_eps=float((slide.get("nested_merge") or {}).get("edge_eps", 3.0)),
            ),
        ),
        dual=DualViewConfig(
            enabled=bool(dual.get("enabled", True)),
            large_pad=float(dual.get("large_pad", 4.0)),
            cover_frac=float(dual.get("cover_frac", 0.72)),
            min_contained=int(dual.get("min_contained", 1)),
            rec_high=float(dual.get("rec_high", 0.8)),
            iou_thresh=float(dual.get("iou_thresh", 0.7)),
        ),
    )
