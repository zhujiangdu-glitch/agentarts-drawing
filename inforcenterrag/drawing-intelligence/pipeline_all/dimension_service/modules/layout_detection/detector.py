"""版面区域检测模块。

通过 AI 模型服务做 RT-DETR 版面检测，再在本进程涂白 ROI 外区域，为下游符号检测与 OCR 提供掩码图。
- 若检出 roi_classes（默认 drawing）：保留 ROI 并集内像素，其余涂白；
- 若无有效 drawing：将 mask_classes（默认 note/table/3d_project）框内涂白，其余保留。
可选保存掩码图、检测框可视化图与 JSON 结果。

调用方传入 config 字典，输出路径由运行时指定：
- save_masked_path：必填，掩码图保存路径
- save_bbox_path：visualization.save_bbox=true 时必填
- save_layout_json_path：visualization.save_json=true 时必填
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

import cv2
import logging
import numpy as np
from PIL import Image

logger = logging.getLogger("dimension_service")

# 模块接受的图像路径类型
ImageInput = Union[str, Path]

# 版面 RT-DETR 中非 roi_classes 的默认涂白类别（无 drawing 时的回退策略）
_DEFAULT_MASK_CLASSES = frozenset({"note", "table", "3d_project"})


@dataclass
class LayoutResult:
    """版面检测模块输出。"""

    image_path: str  # 输入原图绝对路径
    layout_dets: List[Dict[str, Any]]  # 检测框列表，供下游内存使用（分区、ROI 等）
    masked_image: Image.Image  # 掩码后的 RGB 图像（内存）
    masked_path: str  # 掩码图磁盘路径（必填输出）
    layout_json_path: Optional[str] = None  # 检测结果 JSON 保存路径；未开启 save_json 时为 None
    viz_paths: Dict[str, str] = field(default_factory=dict)  # 各输出文件路径，键如 masked / bbox / detections_json
    elapsed_sec: float = 0.0  # 本模块总耗时（秒）


def _class_name(names: object, cid: int) -> str:
    """从 Ultralytics 模型 names（dict 或序列）中解析类别 id 对应的类别名。"""
    nm = names.get(cid) if isinstance(names, dict) else None
    if nm is None and hasattr(names, "__getitem__"):
        try:
            nm = names[cid]
        except Exception:
            nm = str(cid)
    return str(nm) if nm is not None else str(cid)


def ultra_result_to_detections(r, names: object) -> List[Dict[str, Any]]:
    """将 Ultralytics 单张 predict 结果转为统一检测字典列表。

    Args:
        r: model.predict(...)[0] 返回的 Results 对象
        names: 模型类别id到类别名的映射（model.names）

    Returns:
        每项含 class_id、class_name、confidence、xyxy（原图像素左上和右下坐标，float 列表）
    """
    if r.boxes is None or len(r.boxes) == 0:
        return []
    xyxy = r.boxes.xyxy.cpu().numpy()
    conf = r.boxes.conf.cpu().numpy()
    cls_ids = r.boxes.cls.cpu().numpy().astype(int)
    out: List[Dict[str, Any]] = []
    for j in range(len(r.boxes)):
        cid = int(cls_ids[j])
        out.append(
            {
                "class_id": cid,
                "class_name": _class_name(names, cid),
                "confidence": float(conf[j]),
                "xyxy": [
                    float(xyxy[j, 0]),
                    float(xyxy[j, 1]),
                    float(xyxy[j, 2]),
                    float(xyxy[j, 3]),
                ],
            }
        )
    return out


def apply_roi_outside_white(
    img_rgb: Image.Image,
    layout_dets: List[Dict[str, Any]],
    *,
    roi_classes: frozenset[str],
    conf_thresh: float,
) -> Image.Image:
    """保留 roi_classes 检测框并集内的像素，其余区域涂白（像素值设为255）。

    Args:
        img_rgb: 原图 RGB（PIL）
        layout_dets: ultra_result_to_detections 格式的检测列表
        roi_classes: 需保留的版面类别名集合（如 frozenset({"drawing"})）
        conf_thresh: 置信度低于等于此值的框不参与 ROI 并集

    Returns:
        涂白后的 RGB 图像；若无有效 ROI 框则返回原图副本
    """
    arr = np.asarray(img_rgb).copy()
    h, w = arr.shape[:2]
    roi = np.zeros((h, w), dtype=bool)
    for det in layout_dets:
        if float(det.get("confidence", 0)) <= conf_thresh:
            continue
        nm = str(det.get("class_name", "")).strip().lower()
        if nm not in roi_classes:
            continue
        x1, y1, x2, y2 = det["xyxy"]
        x1, y1 = max(0, int(round(x1))), max(0, int(round(y1)))
        x2, y2 = min(w, int(round(x2))), min(h, int(round(y2)))
        if x2 <= x1 or y2 <= y1:
            continue
        roi[y1:y2, x1:x2] = True
    if not np.any(roi):
        return img_rgb
    arr[~roi] = 255
    return Image.fromarray(arr)


def has_roi_union(
    layout_dets: List[Dict[str, Any]],
    *,
    roi_classes: frozenset[str],
    conf_thresh: float,
) -> bool:
    """是否存在置信度达标且属于 roi_classes 的有效检测框（用于选择掩码策略）。"""
    for det in layout_dets:
        if float(det.get("confidence", 0)) <= conf_thresh:
            continue
        nm = str(det.get("class_name", "")).strip().lower()
        if nm not in roi_classes:
            continue
        x1, y1, x2, y2 = det["xyxy"]
        x1, y1 = max(0, int(round(x1))), max(0, int(round(y1)))
        x2, y2 = int(round(x2)), int(round(y2))
        if x2 > x1 and y2 > y1:
            return True
    return False


def apply_mask_inside_classes(
    img_rgb: Image.Image,
    layout_dets: List[Dict[str, Any]],
    *,
    mask_classes: frozenset[str],
    conf_thresh: float,
) -> Image.Image:
    """将 mask_classes 检测框内的像素涂白，框外区域保留原图。

    用于未检出 drawing 时，去掉表栏、说明、三维图等非主图区域。
    """
    arr = np.asarray(img_rgb).copy()
    h, w = arr.shape[:2]
    for det in layout_dets:
        if float(det.get("confidence", 0)) <= conf_thresh:
            continue
        nm = str(det.get("class_name", "")).strip().lower()
        if nm not in mask_classes:
            continue
        x1, y1, x2, y2 = det["xyxy"]
        x1, y1 = max(0, int(round(x1))), max(0, int(round(y1)))
        x2, y2 = min(w, int(round(x2))), min(h, int(round(y2)))
        if x2 <= x1 or y2 <= y1:
            continue
        arr[y1:y2, x1:x2] = 255
    return Image.fromarray(arr)


def apply_layout_mask(
    img_rgb: Image.Image,
    layout_dets: List[Dict[str, Any]],
    *,
    roi_classes: frozenset[str],
    mask_classes: frozenset[str],
    conf_thresh: float,
) -> tuple[Image.Image, str]:
    """按版面检测结果生成掩码图，并返回所用策略名。

    Returns:
        (掩码图, 策略) — 策略为 ``roi_keep``（保留 drawing 区）或 ``exclude_mask``（涂白非主图类）。
    """
    if has_roi_union(layout_dets, roi_classes=roi_classes, conf_thresh=conf_thresh):
        return (
            apply_roi_outside_white(
                img_rgb,
                layout_dets,
                roi_classes=roi_classes,
                conf_thresh=conf_thresh,
            ),
            "roi_keep",
        )
    if mask_classes:
        return (
            apply_mask_inside_classes(
                img_rgb,
                layout_dets,
                mask_classes=mask_classes,
                conf_thresh=conf_thresh,
            ),
            "exclude_mask",
        )
    return img_rgb, "none"


def _imwrite_bgr(path: Path, img_bgr: np.ndarray) -> None:
    """将 BGR ndarray 写入磁盘。

    优先 cv2.imwrite；在含中文等非 ASCII 路径失败时，回退为 imencode + 写二进制。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    if cv2.imwrite(str(path), img_bgr):
        return
    ext = (path.suffix.lower() or ".png").replace(".jpeg", ".jpg")
    if ext not in (".png", ".jpg", ".bmp", ".webp", ".tif", ".tiff"):
        ext = ".png"
    ok, buf = cv2.imencode(ext, img_bgr)
    if not ok:
        raise OSError(f"无法写入图像: {path}")
    path.write_bytes(buf.tobytes())


def save_layout_bbox_from_detections(
    image_path: str,
    layout_dets: List[Dict[str, Any]],
    out_path: str,
    *,
    line_width: int = 2,
) -> None:
    """无 Ultralytics Results 时，用检测列表绘制框图。"""
    path = Path(image_path).expanduser().resolve()
    img_bgr = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if img_bgr is None:
        raise FileNotFoundError(f"无法读取图像: {path}")
    palette = [
        (0, 255, 0),
        (255, 128, 0),
        (0, 128, 255),
        (255, 0, 255),
        (255, 255, 0),
    ]
    for i, det in enumerate(layout_dets):
        xyxy = det.get("xyxy") or []
        if len(xyxy) < 4:
            continue
        x1, y1, x2, y2 = [int(round(v)) for v in xyxy[:4]]
        color = palette[i % len(palette)]
        cv2.rectangle(img_bgr, (x1, y1), (x2, y2), color, max(1, int(line_width)))
        label = f"{det.get('class_name', '?')} {float(det.get('confidence') or 0):.2f}"
        cv2.putText(
            img_bgr,
            label,
            (x1, max(y1 - 4, 12)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            color,
            1,
            cv2.LINE_AA,
        )
    _imwrite_bgr(Path(out_path), img_bgr)


def save_layout_bbox_plot(
    result,
    out_path: str,
    *,
    line_width: int = 2,
    font_size: int = 16,
) -> None:
    """用 Ultralytics Results.plot() 在原图分辨率上绘制检测框并保存。

    框线按类别分色，标签默认含类别名与置信度。plot 已将框映射回原图尺寸。

    Args:
        result: predict 返回的 Results 对象
        out_path: 输出图像路径
        line_width: 框线宽度
        font_size: 标签字号；若当前 ultralytics 版本不支持则自动忽略
    """
    pl_kw: Dict[str, Any] = {"line_width": line_width}
    if font_size is not None:
        pl_kw["font_size"] = font_size
    try:
        plotted = result.plot(**pl_kw)
    except TypeError:
        pl_kw.pop("font_size", None)
        plotted = result.plot(**pl_kw)
    if plotted is None:
        plotted = result.orig_img
    if plotted is None:
        raise RuntimeError("无法生成版面检测可视化图")
    _imwrite_bgr(Path(out_path), plotted)


def _parse_config(config: Dict[str, Any]) -> Dict[str, Any]:
    """规范化调用方传入的 config，供 LayoutDetector 内部使用。

    期望 config 含 weights、conf、infer_imgsz、roi_classes、visualization 等键；
    weights 应为已解析的绝对路径字符串。
    """
    roi = config.get("roi_classes") or ["drawing"]
    if isinstance(roi, (str, bytes)):
        roi_set = frozenset({str(roi).strip().lower()})
    else:
        roi_set = frozenset(str(x).strip().lower() for x in roi)
    mask = config.get("mask_classes")
    if mask is None:
        mask_set = _DEFAULT_MASK_CLASSES
    elif isinstance(mask, (str, bytes)):
        mask_set = frozenset({str(mask).strip().lower()})
    elif not mask:
        mask_set = frozenset()
    else:
        mask_set = frozenset(str(x).strip().lower() for x in mask)
    viz = dict(config.get("visualization") or {})
    return {
        "weights": str(config.get("weights") or ""),
        "conf": float(config.get("conf", 0.25)),
        "infer_imgsz": int(config.get("infer_imgsz", 1280)),
        "roi_classes": roi_set,
        "mask_classes": mask_set,
        "visualization": viz,
        "precision": str(config.get("precision") or "fp16").strip().lower(),
        "contain_suppress": bool(config.get("contain_suppress", True)),
        "inference": str(config.get("inference") or "http").strip().lower(),
        "api_base_url": str(config.get("api_base_url") or "").rstrip("/"),
        "api_mode": str(config.get("api_mode") or "upload"),
        "timeout_sec": int(config.get("timeout_sec") or 180),
    }


def _is_paddle_layout_weights(path: str) -> bool:
    return ".pdparams" in Path(path).name.lower()


def _save_layout_json(path: Path, image_path: str, layout_dets: List[Dict[str, Any]]) -> str:
    """将检测列表写入 JSON 文件（image + detections 结构）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"image": image_path, "detections": layout_dets}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return str(path)


class LayoutDetector:
    """版面检测器：封装 RT-DETR 推理、非 ROI 区域涂白与可选可视化。

    Args:
        config: 版面检测配置字典（见 _parse_config）
        model: 可选，传入已加载的后端实例以便批量复用，避免重复加载权重
    """

    def __init__(self, config: Dict[str, Any], model: Optional[Any] = None) -> None:
        self._cfg = _parse_config(config)
        self._model = model

    @property
    def model(self) -> Any:
        if self._model is not None:
            return self._model
        raise RuntimeError("版面推理已迁到 AI 模型服务，本进程不再加载 GPU 模型")

    def _predict(self, image_path: ImageInput, *, conf: Optional[float] = None):
        """对单张图像执行一次版面检测（HTTP 调 AI 模型服务）。"""
        path = str(Path(image_path).expanduser().resolve())
        if not Path(path).is_file():
            raise FileNotFoundError(f"图像不存在: {path}")
        use_conf = self._cfg["conf"] if conf is None else float(conf)
        if self._model is not None:
            if hasattr(self._model, "detect"):
                return self._model.detect(path, conf=use_conf), None
            r = self._model.predict(
                source=path,
                imgsz=self._cfg["infer_imgsz"],
                conf=use_conf,
                verbose=False,
            )[0]
            names = getattr(self._model, "names", None) or {}
            return ultra_result_to_detections(r, names), r
        from pipeline_shared.ai_model_client import load_ai_model_service_url
        from pipeline_shared.layout_client import fetch_layout_detections

        base = self._cfg["api_base_url"] or load_ai_model_service_url()
        dets = fetch_layout_detections(
            path,
            base_url=base,
            conf=use_conf,
            mode=str(self._cfg.get("api_mode") or "upload"),
            timeout_sec=int(self._cfg.get("timeout_sec") or 180),
        )
        return dets, None

    def detect(self, image_path: ImageInput, *, conf: Optional[float] = None) -> List[Dict[str, Any]]:
        """仅执行版面检测推理，不涂白、不落盘。

        Args:
            image_path: 输入原图路径。
            conf: 可选覆盖实例默认置信度。

        Returns:
            ultra_result_to_detections 格式的检测列表。
        """
        layout_dets, _ = self._predict(image_path, conf=conf)
        return layout_dets

    def mask_outside_roi(
        self,
        img_rgb: Image.Image,
        layout_dets: List[Dict[str, Any]],
    ) -> Image.Image:
        """按 roi_classes / mask_classes 生成掩码图（见 apply_layout_mask）。"""
        masked, _ = apply_layout_mask(
            img_rgb,
            layout_dets,
            roi_classes=self._cfg["roi_classes"],
            mask_classes=self._cfg["mask_classes"],
            conf_thresh=self._cfg["conf"],
        )
        return masked

    def run(
        self,
        image_path: ImageInput,
        *,
        save_masked_path: ImageInput,
        save_bbox_path: Optional[ImageInput] = None,
        save_layout_json_path: Optional[ImageInput] = None,
    ) -> LayoutResult:
        """完整流程：检测 → 涂白 → 保存掩码；按配置可选保存框图与 JSON。

        Args:
            image_path: 输入原图路径
            save_masked_path: 掩码图输出路径（必填）
            save_bbox_path: 框图路径；visualization.save_bbox=true 时必填
            save_layout_json_path: JSON 路径；visualization.save_json=true 时必填

        Returns:
            LayoutResult
        """
        # --- 入参校验：掩码路径必填（下游 YOLO/OCR 依赖 masked 图）---
        if save_masked_path is None:
            raise ValueError("save_masked_path 不能为空")

        t0 = time.perf_counter()

        # --- 路径规范化 ---
        path = str(Path(image_path).expanduser().resolve())
        if not Path(path).is_file():
            raise FileNotFoundError(f"图像不存在: {path}")

        masked_path = Path(save_masked_path).expanduser().resolve()
        masked_path.parent.mkdir(parents=True, exist_ok=True)

        # --- 可视化开关与输出路径：由 config.visualization 控制，路径由调用方传入 ---
        viz_cfg = self._cfg["visualization"]
        if viz_cfg.get("save_bbox", False):
            if not save_bbox_path:
                raise ValueError("配置 visualization.save_bbox=true 时，save_bbox_path 不能为空")
        if viz_cfg.get("save_json", False):
            if not save_layout_json_path:
                raise ValueError("配置 visualization.save_json=true 时，save_layout_json_path 不能为空")

        # --- 核心：predict，得到检测列表 + Results，执行图像涂白逻辑 ---
        layout_dets, predict_result = self._predict(path)
        img_orig = Image.open(path).convert("RGB")
        masked_image, mask_strategy = apply_layout_mask(
            img_orig,
            layout_dets,
            roi_classes=self._cfg["roi_classes"],
            mask_classes=self._cfg["mask_classes"],
            conf_thresh=self._cfg["conf"],
        )
        if mask_strategy == "exclude_mask":
            logger.info(
                "版面未检出 roi_classes=%s，回退为涂白 mask_classes=%s",
                sorted(self._cfg["roi_classes"]),
                sorted(self._cfg["mask_classes"]),
            )
        elif mask_strategy == "none":
            logger.warning(
                "版面未检出 roi_classes=%s 且 mask_classes 为空，掩码图等同原图",
                sorted(self._cfg["roi_classes"]),
            )
        masked_image.save(masked_path)

        # --- 可选可视化落盘：JSON 留档；框图用 Ultralytics plot（按类别分色）---
        layout_json_path: Optional[str] = None
        viz_paths: Dict[str, str] = {"masked": str(masked_path)}
        if viz_cfg.get("save_json", False):
            json_path = Path(save_layout_json_path).expanduser().resolve()
            layout_json_path = _save_layout_json(json_path, path, layout_dets)
            viz_paths["detections_json"] = layout_json_path

        if viz_cfg.get("save_bbox", False):
            bbox_out = str(Path(save_bbox_path).expanduser().resolve())
            if predict_result is not None:
                save_layout_bbox_plot(
                    predict_result,
                    bbox_out,
                    line_width=int(viz_cfg.get("line_width", 2)),
                    font_size=int(viz_cfg.get("font_size", 16)),
                )
            else:
                save_layout_bbox_from_detections(
                    path,
                    layout_dets,
                    bbox_out,
                    line_width=int(viz_cfg.get("line_width", 2)),
                )
            viz_paths["bbox"] = bbox_out

        elapsed = time.perf_counter() - t0
        # 结果返回
        return LayoutResult(
            image_path=path,
            layout_dets=layout_dets,
            masked_image=masked_image,
            masked_path=str(masked_path),
            layout_json_path=layout_json_path,
            viz_paths=viz_paths,
            elapsed_sec=elapsed,
        )


def _layout_inference_http(config: Dict[str, Any]) -> bool:
    mode = str(config.get("inference") or "http").strip().lower()
    return mode in {"http", "remote", "api"}


def _run_layout_postprocess(
    path: str,
    layout_dets: List[Dict[str, Any]],
    cfg: Dict[str, Any],
    *,
    save_masked_path: ImageInput,
    save_bbox_path: Optional[ImageInput] = None,
    save_layout_json_path: Optional[ImageInput] = None,
    predict_result: Any = None,
    t0: Optional[float] = None,
) -> LayoutResult:
    """共用后处理：涂白、落盘掩码/JSON/框图。"""
    import time as _time

    t_start = t0 if t0 is not None else _time.perf_counter()
    masked_path = Path(save_masked_path).expanduser().resolve()
    masked_path.parent.mkdir(parents=True, exist_ok=True)

    viz_cfg = cfg["visualization"]
    if viz_cfg.get("save_bbox", False) and not save_bbox_path:
        raise ValueError("配置 visualization.save_bbox=true 时，save_bbox_path 不能为空")
    if viz_cfg.get("save_json", False) and not save_layout_json_path:
        raise ValueError("配置 visualization.save_json=true 时，save_layout_json_path 不能为空")

    img_orig = Image.open(path).convert("RGB")
    masked_image, mask_strategy = apply_layout_mask(
        img_orig,
        layout_dets,
        roi_classes=cfg["roi_classes"],
        mask_classes=cfg["mask_classes"],
        conf_thresh=cfg["conf"],
    )
    if mask_strategy == "exclude_mask":
        logger.info(
            "版面未检出 roi_classes=%s，回退为涂白 mask_classes=%s",
            sorted(cfg["roi_classes"]),
            sorted(cfg["mask_classes"]),
        )
    elif mask_strategy == "none":
        logger.warning(
            "版面未检出 roi_classes=%s 且 mask_classes 为空，掩码图等同原图",
            sorted(cfg["roi_classes"]),
        )
    masked_image.save(masked_path)

    layout_json_path: Optional[str] = None
    viz_paths: Dict[str, str] = {"masked": str(masked_path)}
    if viz_cfg.get("save_json", False):
        json_path = Path(save_layout_json_path).expanduser().resolve()
        layout_json_path = _save_layout_json(json_path, path, layout_dets)
        viz_paths["detections_json"] = layout_json_path

    if viz_cfg.get("save_bbox", False):
        bbox_out = str(Path(save_bbox_path).expanduser().resolve())
        if predict_result is not None:
            save_layout_bbox_plot(
                predict_result,
                bbox_out,
                line_width=int(viz_cfg.get("line_width", 2)),
                font_size=int(viz_cfg.get("font_size", 16)),
            )
        else:
            save_layout_bbox_from_detections(
                path,
                layout_dets,
                bbox_out,
                line_width=int(viz_cfg.get("line_width", 2)),
            )
        viz_paths["bbox"] = bbox_out

    elapsed = _time.perf_counter() - t_start
    return LayoutResult(
        image_path=path,
        layout_dets=layout_dets,
        masked_image=masked_image,
        masked_path=str(masked_path),
        layout_json_path=layout_json_path,
        viz_paths=viz_paths,
        elapsed_sec=elapsed,
    )


def run_layout_detection(
    image_path: ImageInput,
    config: Dict[str, Any],
    *,
    save_masked_path: ImageInput,
    save_bbox_path: Optional[ImageInput] = None,
    save_layout_json_path: Optional[ImageInput] = None,
    model: Optional[Any] = None,
) -> LayoutResult:
    """版面检测模块函数式入口（无需显式实例化 LayoutDetector）。

    inference=http 时走 AI 模型服务；否则本地 LayoutDetector。
    """
    if save_masked_path is None:
        raise ValueError("save_masked_path 不能为空")

    path = str(Path(image_path).expanduser().resolve())
    if not Path(path).is_file():
        raise FileNotFoundError(f"图像不存在: {path}")

    cfg = _parse_config(config)
    t0 = time.perf_counter()

    if _layout_inference_http(config):
        from pipeline_shared.layout_client import fetch_layout_detections

        from pipeline_shared.ai_model_client import load_ai_model_service_url

        base_url = str(config.get("api_base_url") or load_ai_model_service_url()).strip()
        timeout_sec = int(config.get("timeout_sec") or 180)
        mode = str(config.get("api_mode") or "upload").strip().lower()
        layout_dets = fetch_layout_detections(
            path,
            base_url=base_url,
            conf=cfg["conf"],
            mode=mode,
            timeout_sec=timeout_sec,
        )
        return _run_layout_postprocess(
            path,
            layout_dets,
            cfg,
            save_masked_path=save_masked_path,
            save_bbox_path=save_bbox_path,
            save_layout_json_path=save_layout_json_path,
            predict_result=None,
            t0=t0,
        )

    layout_dets, predict_result = LayoutDetector(config, model=model)._predict(path)
    return _run_layout_postprocess(
        path,
        layout_dets,
        cfg,
        save_masked_path=save_masked_path,
        save_bbox_path=save_bbox_path,
        save_layout_json_path=save_layout_json_path,
        predict_result=predict_result,
        t0=t0,
    )
