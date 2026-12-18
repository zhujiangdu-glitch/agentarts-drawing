#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""[SERVICE-SHELL] Layout→OCR→VLM 工程图文本四块提取（text-extract 规范模块）。

工程图纸 Pipeline：版面检测 → 裁切 → **table 打标** → 条件 OCR → 按标签抽取。
002 / fonts / layout_dec 在 ``text_extract_service/assets/``；
顶层 ``pipeline_all/text_coord/`` 为 symlink（与 ``paper2slices`` 同级导航入口）。

编排契约：
  - table：先用裁片原图打标；纯 other 跳过 OCR+抽取；有内容标签再 OCR→抽取
  - note：固定 technical_requirements，始终 OCR→抽取（不打标）
  - note 抽取要求 VLM 按图上「汉字字宽」把行内长空隙写入 text 空格（不做 OCR 几何兜底）
  - 抽取阶段 VLM 输入由 ``pipeline.structure_extract_mode`` 控制：
    - **grounded**（默认）：原切图 + OCR JSON；``use_dual_panel`` 可开双面板
    - **crop_only**：仅切图 + 业务标签 prompt；语义由 VLM，坐标由后端 OCR 文本匹配回绑
  - OCR 复原面板仍落盘（``*_ocr_panel.png``）供人看；crop_only 时不送 VLM
  - 坐标由 ocr_line_indices 回绑（grounded 由 VLM 填索引；crop_only 由后端匹配 OCR 文本）
  - 裁切 ``page_xyxy`` 直接用版面检测框（不外扩）
  - 整合：跨裁片追加/拼装，不改写上游单裁片结果

阶段与中间产物（每页）：
  stage0_page/page.png
  stage1_layout/detections.json, layout_vis.png
  stage2_crops/{table|note}_XX.png + *_meta.json
  stage3_ocr/{crop_id}_ocr.json（other 可写 skipped 占位）, *_vlm_input.png, *_ocr_panel.png, *_ocr_vis.png
  stage4_vlm/{crop_id}_tags.json, {crop_id}_result.json, {crop_id}_vlm_raw.txt
  final/merged.json
"""

from __future__ import annotations

import argparse
import base64
import colorsys
import importlib.util
import json
import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import fitz  # PyMuPDF
from PIL import Image, ImageDraw, ImageFont

_PIPELINE_MODULE_DIR = Path(__file__).resolve().parent
_PIPELINE_ALL = _PIPELINE_MODULE_DIR.parents[1]


def _resolve_vlm_assets_dir() -> Path:
    """002 demo / fonts / layout_dec 根目录。

    优先 ``text_extract_service/assets``；旧中文路径（常为 symlink）作兼容。
    """
    candidates = (
        _PIPELINE_ALL / "text_extract_service" / "assets",
        _PIPELINE_ALL / "text_coord",
        # 历史中文目录名（若仍存在）
        _PIPELINE_ALL / "vlm提取文本区域坐标",
    )
    for cand in candidates:
        if (cand / "002_vlm_text_region_demo.py").is_file() or (cand / "fonts").is_dir():
            return cand.resolve()
    raise FileNotFoundError(
        "未找到 text-extract VLM 资产目录（002/fonts）；已尝试: "
        + ", ".join(str(p) for p in candidates)
    )


_VLM_LEGACY_DIR = _resolve_vlm_assets_dir()
_SCRIPT_DIR = _VLM_LEGACY_DIR

# ---------------------------------------------------------------------------
# 脚本顶部配置（命令行可覆盖部分项）
# ---------------------------------------------------------------------------
DEFAULT_INPUT_PATH: str = str(_SCRIPT_DIR / "data_test")
DEFAULT_OUTPUT_DIR: str = str(_SCRIPT_DIR / "pipeline_output")


def _default_layout_weights_path() -> str:
    """CLI 默认版面权重（可选）。推理走 AI 模型服务时本仓无 registry，返回空。"""
    from pipeline_shared.model_registry import try_resolve_model_weights

    path = try_resolve_model_weights("layout_rtdetr")
    return str(path) if path else ""


LAYOUT_WEIGHTS: str = _default_layout_weights_path()

RASTER_DPI: int = 150
LAYOUT_IMGSZ: int = 1280
LAYOUT_CONF: float = 0.5
CROP_PAD_PX: int = 0
# 裁切不加外扩：直接消费版面检测 xyxy（仅 clamp 到页边界）。
# 曾用 pad=8 易把框缘外区号等杂质纳入 OCR；与「检测框=OCR 区域」可视化也不一致。
NOTE_IOU_MERGE_THRESH: float = 0.55
OCR_MIN_SCORE: float = 0.0

# 与 002_vlm_text_region_demo.py 保持一致，通过动态加载复用 VLM 调用栈
VLM_BACKEND: str = "openai"  # "openai" | "ollama"

RUN_LAYOUT: bool = True
RUN_OCR: bool = True
RUN_VLM: bool = True

IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"})
LAYOUT_CLASS_COLORS: Dict[str, Tuple[int, int, int]] = {
    "drawing": (46, 134, 222),
    "note": (255, 140, 0),
    "table": (220, 53, 69),
}


@dataclass(frozen=True)
class RasterPageSource:
    path: str
    page_index_0: int
    total_pages: int
    is_pdf: bool

    @property
    def page_1based(self) -> int:
        return self.page_index_0 + 1

    def label(self) -> str:
        base = os.path.basename(self.path)
        if self.is_pdf:
            return f"{base} 第{self.page_1based}/{self.total_pages}页"
        return f"{base}（图像）"


def _sanitize_dir_name(name: str, max_len: int = 80) -> str:
    s = re.sub(r"[^\w\-.]+", "_", name, flags=re.UNICODE).strip("._")
    return (s or "item")[:max_len]


def _is_pdf_path(path: str) -> bool:
    return path.lower().endswith(".pdf")


def _is_image_path(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in IMAGE_EXTENSIONS


def _parse_pages_arg(pages_arg: Optional[str], total: int) -> List[int]:
    if not pages_arg or not str(pages_arg).strip():
        return list(range(total))
    out_1based: List[int] = []
    for part in str(pages_arg).split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            lo, hi = int(a.strip()), int(b.strip())
            if lo > hi:
                lo, hi = hi, lo
            for p in range(lo, hi + 1):
                out_1based.append(p)
        else:
            out_1based.append(int(part))
    seen = set()
    zero_based: List[int] = []
    for p1 in sorted(out_1based):
        if p1 < 1 or p1 > total:
            raise ValueError(f"页码超出范围: {p1}（共 {total} 页）")
        i0 = p1 - 1
        if i0 not in seen:
            seen.add(i0)
            zero_based.append(i0)
    return zero_based


def pdf_get_page_count(pdf_path: str) -> int:
    doc = fitz.open(pdf_path)
    try:
        return len(doc)
    finally:
        doc.close()


def collect_raster_page_sources(input_path: str, pages_arg: Optional[str]) -> List[RasterPageSource]:
    ap = os.path.abspath(os.path.expanduser(input_path.strip()))
    if not os.path.exists(ap):
        raise FileNotFoundError(f"路径不存在: {ap}")
    out: List[RasterPageSource] = []

    def add_pdf_pages(pdf_path: str) -> None:
        total = pdf_get_page_count(pdf_path)
        for i in _parse_pages_arg(pages_arg, total):
            out.append(RasterPageSource(path=pdf_path, page_index_0=i, total_pages=total, is_pdf=True))

    if os.path.isfile(ap):
        if _is_pdf_path(ap):
            add_pdf_pages(ap)
        elif _is_image_path(ap):
            out.append(RasterPageSource(path=ap, page_index_0=0, total_pages=1, is_pdf=False))
        else:
            raise ValueError(f"不支持的文件类型: {ap}")
        return out
    if os.path.isdir(ap):
        for name in sorted(os.listdir(ap)):
            fp = os.path.join(ap, name)
            if not os.path.isfile(fp):
                continue
            if _is_pdf_path(fp):
                add_pdf_pages(fp)
            elif _is_image_path(fp):
                out.append(RasterPageSource(path=fp, page_index_0=0, total_pages=1, is_pdf=False))
        return out
    raise ValueError(f"不是文件或目录: {ap}")


def render_source_to_pil(src: RasterPageSource, dpi: int) -> Image.Image:
    if src.is_pdf:
        doc = fitz.open(src.path)
        try:
            pix = doc[src.page_index_0].get_pixmap(dpi=dpi)
            return Image.open(BytesIO(pix.tobytes("png"))).convert("RGB")
        finally:
            doc.close()
    doc = fitz.open(src.path)
    try:
        pix = doc[0].get_pixmap(dpi=dpi)
        return Image.open(BytesIO(pix.tobytes("png"))).convert("RGB")
    finally:
        doc.close()


def output_item_dir_name(seq: int, src: RasterPageSource) -> str:
    stem = _sanitize_dir_name(os.path.splitext(os.path.basename(src.path))[0])
    if src.is_pdf:
        return f"{seq:04d}_{stem}_p{src.page_1based:03d}of{src.total_pages:03d}"
    return f"{seq:04d}_{stem}_image"


def job_dir_basename_from_input(input_path: str) -> str:
    ap = os.path.abspath(os.path.expanduser(input_path.strip()))
    if os.path.isdir(ap):
        return os.path.basename(ap.rstrip(os.sep)) or "folder_batch"
    if os.path.isfile(ap):
        return os.path.splitext(os.path.basename(ap))[0]
    return "job"


def _color_for_layout_class(class_name: str) -> Tuple[int, int, int]:
    if class_name in LAYOUT_CLASS_COLORS:
        return LAYOUT_CLASS_COLORS[class_name]
    h = abs(hash(class_name)) % 360
    r, g, b = colorsys.hls_to_rgb(h / 360.0, 0.45, 0.75)
    return int(r * 255), int(g * 255), int(b * 255)


def detections_from_result(result: Any, names: Dict[int, str]) -> List[Dict[str, Any]]:
    detections: List[Dict[str, Any]] = []
    if result.boxes is None or len(result.boxes) == 0:
        return detections
    xyxy = result.boxes.xyxy.cpu().numpy()
    conf = result.boxes.conf.cpu().numpy()
    cls_ids = result.boxes.cls.cpu().numpy().astype(int)
    for j in range(len(result.boxes)):
        cid = int(cls_ids[j])
        detections.append(
            {
                "class_id": cid,
                "class_name": names.get(cid, str(cid)),
                "confidence": float(conf[j]),
                "xyxy": xyxy[j].tolist(),
            }
        )
    return detections


def draw_layout_vis(image: Image.Image, detections: List[Dict[str, Any]]) -> Image.Image:
    vis = image.copy()
    draw = ImageDraw.Draw(vis)
    font = _resolve_font(16)
    for det in sorted(detections, key=lambda d: float(d.get("confidence") or 0)):
        x1, y1, x2, y2 = [float(v) for v in det["xyxy"]]
        class_name = str(det.get("class_name") or "?")
        conf = float(det.get("confidence") or 0)
        color = _color_for_layout_class(class_name)
        draw.rectangle([x1, y1, x2, y2], outline=color, width=3)
        label = f"{class_name} {conf:.2f}"
        draw.text((x1, max(0, y1 - 16)), label, fill=color, font=font)
    return vis


def _import_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载模块: {path}")
    mod = importlib.util.module_from_spec(spec)
    # 须在 exec_module 前注册，否则模块内 @dataclass 等装饰器会找不到 __module__
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _load_vlm_demo() -> Any:
    mod = _import_module("vlm_extract_demo_002", _SCRIPT_DIR / "002_vlm_text_region_demo.py")
    mod.VLM_BACKEND = VLM_BACKEND
    return mod


def _log(msg: str) -> None:
    print(msg, flush=True)


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _pil_to_base64_uri(img: Image.Image) -> str:
    buf = BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
    return f"data:image/png;base64,{b64}"


def _box_area(xyxy: List[float]) -> float:
    x1, y1, x2, y2 = xyxy
    return max(0.0, x2 - x1) * max(0.0, y2 - y1)


def _box_iou(a: List[float], b: List[float]) -> float:
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    union = _box_area(a) + _box_area(b) - inter
    return inter / union if union > 0 else 0.0


def _clamp_crop_xyxy(xyxy: List[float], w: int, h: int, pad: int = 0) -> Tuple[int, int, int, int]:
    """检测框 → 整数裁切框；默认不外扩，仅钳到页内。"""
    x1, y1, x2, y2 = xyxy
    x1 = max(0, int(x1) - pad)
    y1 = max(0, int(y1) - pad)
    x2 = min(w, int(x2) + pad)
    y2 = min(h, int(y2) + pad)
    if x2 <= x1:
        x2 = min(w, x1 + 1)
    if y2 <= y1:
        y2 = min(h, y1 + 1)
    return x1, y1, x2, y2


def _norm_box_page_pixel(box_page: List[float], page_w: int, page_h: int) -> List[float]:
    x1, y1, x2, y2 = box_page
    return [
        round(x1 / page_w * 1000.0, 2),
        round(y1 / page_h * 1000.0, 2),
        round(x2 / page_w * 1000.0, 2),
        round(y2 / page_h * 1000.0, 2),
    ]


def _merge_boxes(boxes: List[List[float]]) -> Optional[List[float]]:
    if not boxes:
        return None
    xs1 = [b[0] for b in boxes]
    ys1 = [b[1] for b in boxes]
    xs2 = [b[2] for b in boxes]
    ys2 = [b[3] for b in boxes]
    return [min(xs1), min(ys1), max(xs2), max(ys2)]


@dataclass
class CropSpec:
    crop_id: str
    region_type: str  # table | note
    det_index: int
    class_name: str
    confidence: float
    page_xyxy: Tuple[int, int, int, int]
    meta: Dict[str, Any] = field(default_factory=dict)


def _dedupe_detections(detections: List[Dict[str, Any]], iou_thresh: float) -> List[Dict[str, Any]]:
    """同类框 IoU 过高时保留置信度更高者。"""
    ordered = sorted(detections, key=lambda d: float(d.get("confidence") or 0), reverse=True)
    kept: List[Dict[str, Any]] = []
    for det in ordered:
        box = det.get("xyxy")
        if not isinstance(box, list) or len(box) != 4:
            continue
        dup = False
        for k in kept:
            kb = k.get("xyxy")
            if isinstance(kb, list) and len(kb) == 4 and _box_iou(box, kb) >= iou_thresh:
                dup = True
                break
        if not dup:
            kept.append(det)
    return kept


def build_crops_from_layout(
    detections: List[Dict[str, Any]],
    page_w: int,
    page_h: int,
    pad: int,
) -> List[CropSpec]:
    """版面检测框 → 待 OCR/VLM 的裁片列表。

    - class=table：每框一个 ``table_XX``（一页可有多张表）；``page_xyxy`` 与检测框一致（无外扩）。
      后续各自 OCR→（拟）打标→按标签结构化，再在 ``merge_page_results`` 追加拼成整页四块。
    - class=note：去重后切 ``note_XX``，专供技术要求。
    - table 按面积从大到小排序，仅影响 crop_id 编号，不影响最终语义合并。
    """
    tables = [d for d in detections if str(d.get("class_name", "")).lower() == "table"]
    notes = [d for d in detections if str(d.get("class_name", "")).lower() == "note"]
    notes = _dedupe_detections(notes, NOTE_IOU_MERGE_THRESH)
    tables = sorted(tables, key=lambda d: _box_area(d.get("xyxy", [0, 0, 0, 0])), reverse=True)

    crops: List[CropSpec] = []
    for i, det in enumerate(tables):
        xyxy = det["xyxy"]
        px = _clamp_crop_xyxy(xyxy, page_w, page_h, pad)
        crops.append(
            CropSpec(
                crop_id=f"table_{i:02d}",
                region_type="table",
                det_index=i,
                class_name="table",
                confidence=float(det.get("confidence") or 0),
                page_xyxy=px,
                meta={"source_xyxy": xyxy},
            )
        )
    for i, det in enumerate(notes):
        xyxy = det["xyxy"]
        px = _clamp_crop_xyxy(xyxy, page_w, page_h, pad)
        crops.append(
            CropSpec(
                crop_id=f"note_{i:02d}",
                region_type="note",
                det_index=i,
                class_name="note",
                confidence=float(det.get("confidence") or 0),
                page_xyxy=px,
                meta={"source_xyxy": xyxy},
            )
        )
    return crops


def save_crop(page_img: Image.Image, crop: CropSpec, out_dir: Path) -> Dict[str, Any]:
    x1, y1, x2, y2 = crop.page_xyxy
    crop_img = page_img.crop((x1, y1, x2, y2))
    crop_path = out_dir / f"{crop.crop_id}.png"
    crop_img.save(crop_path)
    meta = {
        "crop_id": crop.crop_id,
        "region_type": crop.region_type,
        "class_name": crop.class_name,
        "confidence": crop.confidence,
        "page_xyxy": list(crop.page_xyxy),
        "crop_width": crop_img.width,
        "crop_height": crop_img.height,
        "page_width": page_img.width,
        "page_height": page_img.height,
        "crop_path": crop_path.name,
        **crop.meta,
    }
    _write_json(out_dir / f"{crop.crop_id}_meta.json", meta)
    return meta


BUNDLED_CJK_FONT = _SCRIPT_DIR / "fonts" / "NotoSansCJKsc-Regular.otf"

FONT_CANDIDATES = (
    str(BUNDLED_CJK_FONT),
    str(_SCRIPT_DIR / "fonts" / "NotoSansSC-Regular.otf"),
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
)

_FONT_CACHE: Dict[int, ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}


def _resolve_font(size: int = 14) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if size in _FONT_CACHE:
        return _FONT_CACHE[size]
    for fp in FONT_CANDIDATES:
        if os.path.isfile(fp):
            try:
                font = ImageFont.truetype(fp, size=size)
                _FONT_CACHE[size] = font
                return font
            except OSError:
                pass
    font = ImageFont.load_default()
    _FONT_CACHE[size] = font
    return font


def _text_bbox(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont) -> Tuple[int, int, int, int]:
    return draw.textbbox((0, 0), text, font=font)


def _to_list(val: Any) -> List[Any]:
    """将 PaddleOCR 返回的 list/ndarray 等安全转为 Python list。"""
    if val is None:
        return []
    if isinstance(val, list):
        return val
    if isinstance(val, tuple):
        return list(val)
    try:
        import numpy as np

        if isinstance(val, np.ndarray):
            return val.tolist() if val.ndim > 0 else [val.item()]
    except ImportError:
        pass
    try:
        return list(val)
    except TypeError:
        return [val]


def _box4(val: Any) -> Optional[List[float]]:
    if val is None:
        return None
    if isinstance(val, dict):
        return None
    try:
        if hasattr(val, "tolist"):
            val = val.tolist()
        if isinstance(val, (list, tuple)) and len(val) >= 4:
            return [float(val[0]), float(val[1]), float(val[2]), float(val[3])]
    except (TypeError, ValueError, IndexError):
        return None
    return None


def _paddle_result_to_dict(res: Any) -> Dict[str, Any]:
    if isinstance(res, dict):
        return res
    if hasattr(res, "json"):
        try:
            j = res.json
            return j if isinstance(j, dict) else dict(j)
        except Exception:
            pass
    out: Dict[str, Any] = {}
    for key in ("rec_texts", "rec_scores", "rec_boxes", "rec_polys", "dt_polys"):
        if hasattr(res, key):
            out[key] = getattr(res, key)
    return out


def run_ocr_on_crop(
    ocr_engine: Any,
    crop_path: Path,
    crop_meta: Dict[str, Any],
    min_score: float,
) -> Dict[str, Any]:
    # PaddleOCR/PaddleX 非线程安全：并发 predict 会 double-free 拖垮整个 :8070 进程
    with _PADDLEOCR_LOCK:
        results = ocr_engine.predict(str(crop_path))
    if not results:
        return {"lines": [], "line_count": 0}

    raw = _paddle_result_to_dict(results[0])
    texts = _to_list(raw.get("rec_texts"))
    scores = _to_list(raw.get("rec_scores"))
    boxes = _to_list(raw.get("rec_boxes"))

    px0, py0 = crop_meta["page_xyxy"][:2]
    page_w = int(crop_meta["page_width"])
    page_h = int(crop_meta["page_height"])

    lines: List[Dict[str, Any]] = []
    for i, text in enumerate(texts):
        t = str(text or "").strip()
        sc = float(scores[i]) if i < len(scores) else 0.0
        if not t and sc < min_score:
            continue
        if sc < min_score:
            continue
        box_crop: Optional[List[float]] = None
        box_page: Optional[List[float]] = None
        coords = _box4(boxes[i]) if i < len(boxes) else None
        if coords is not None:
            cx1, cy1, cx2, cy2 = coords
            box_crop = [cx1, cy1, cx2, cy2]
            box_page = [px0 + cx1, py0 + cy1, px0 + cx2, py0 + cy2]
        lines.append(
            {
                "index": i,
                "text": t,
                "score": round(sc, 4),
                "box_crop": box_crop,
                "box_page": box_page,
                "box_page_norm": _norm_box_page_pixel(box_page, page_w, page_h) if box_page else None,
            }
        )

    return {
        "crop_id": crop_meta.get("crop_id"),
        "region_type": crop_meta.get("region_type"),
        "ocr_engine": "PaddleOCR",
        "line_count": len(lines),
        "lines": lines,
        "raw_keys": sorted(raw.keys()) if isinstance(raw, dict) else [],
    }


def _fit_font_for_box(
    draw: ImageDraw.ImageDraw,
    text: str,
    box: List[float],
    max_size: int = 14,
    min_size: int = 8,
) -> Tuple[ImageFont.FreeTypeFont | ImageFont.ImageFont, str]:
    x1, y1, x2, y2 = (float(v) for v in box)
    max_w = max(8.0, x2 - x1 - 2)
    max_h = max(8.0, y2 - y1 - 2)
    display = text
    for size in range(max_size, min_size - 1, -1):
        font = _resolve_font(size)
        tb = _text_bbox(draw, display, font)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        if tw <= max_w and th <= max_h:
            return font, display
    font = _resolve_font(min_size)
    ell = "…"
    lo, hi = 0, len(display)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        cand = display[:mid] + ell
        tb = _text_bbox(draw, cand, font)
        if tb[2] - tb[0] <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return font, (display[:lo] + ell) if lo > 0 else ell


def _draw_indexed_text_in_box(
    draw: ImageDraw.ImageDraw,
    ln: Dict[str, Any],
    font_hint: int = 13,
) -> None:
    box = ln.get("box_crop")
    if not isinstance(box, list) or len(box) != 4:
        return
    x1, y1, x2, y2 = (float(v) for v in box)
    idx = ln.get("index")
    text = str(ln.get("text") or "")
    label = f"[{idx}]{text}"
    draw.rectangle([x1, y1, x2, y2], outline=(0, 150, 0), width=1)
    font, label = _fit_font_for_box(draw, label, box, max_size=font_hint)
    tb = _text_bbox(draw, label, font)
    tw, th = tb[2] - tb[0], tb[3] - tb[1]
    tx = x1 + max(0.0, (x2 - x1 - tw) / 2.0)
    ty = y1 + max(0.0, (y2 - y1 - th) / 2.0)
    draw.text((tx, ty), label, fill=(20, 20, 180), font=font)


def render_ocr_text_panel(
    width: int,
    height: int,
    ocr_lines: List[Dict[str, Any]],
) -> Image.Image:
    """白底同布局 OCR 复原图：绿框 + [i]文本。"""
    panel = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(panel)
    for ln in ocr_lines or []:
        _draw_indexed_text_in_box(draw, ln)
    return panel


def build_vlm_dual_panel(
    crop_path: Path,
    ocr_payload: Dict[str, Any],
    out_path: Optional[Path] = None,
    *,
    gap_px: int = 6,
) -> Image.Image:
    """左原图 + 右 OCR 白底同布局 panel，供 VLM 推理（回滚实验用）。"""
    crop = Image.open(crop_path).convert("RGB")
    w, h = crop.size
    panel = render_ocr_text_panel(w, h, ocr_payload.get("lines") or [])
    dual_w = w * 2 + gap_px
    dual = Image.new("RGB", (dual_w, h), (235, 235, 235))
    dual.paste(crop, (0, 0))
    dual.paste(panel, (w + gap_px, 0))
    draw = ImageDraw.Draw(dual)
    sep_x = w + gap_px // 2
    draw.line([(sep_x, 0), (sep_x, h)], fill=(160, 160, 160), width=max(1, gap_px))
    banner_font = _resolve_font(12)
    draw.text((4, 2), "原图", fill=(80, 80, 80), font=banner_font)
    draw.text((w + gap_px + 4, 2), "OCR参考", fill=(80, 80, 80), font=banner_font)
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        dual.save(out_path)
    return dual


def prepare_vlm_input_image(
    crop_path: Path,
    ocr_payload: Dict[str, Any],
    stage3_dir: Path,
    crop_id: str,
    *,
    use_dual_panel: bool,
) -> Path:
    """准备 VLM 输入图，并始终落盘 OCR 复原面板供人看。

    - ``{crop_id}_ocr_panel.png``：白底 OCR 复原（人工对照，默认不进 VLM）
    - ``{crop_id}_vlm_input.png``：use_dual 时为双面板，否则为原图切图
    """
    stage3_dir.mkdir(parents=True, exist_ok=True)
    crop = Image.open(crop_path).convert("RGB")
    w, h = crop.size
    panel = render_ocr_text_panel(w, h, (ocr_payload or {}).get("lines") or [])
    panel_path = stage3_dir / f"{crop_id}_ocr_panel.png"
    panel.save(panel_path)
    vlm_path = stage3_dir / f"{crop_id}_vlm_input.png"
    if use_dual_panel:
        build_vlm_dual_panel(crop_path, ocr_payload, vlm_path)
    else:
        crop.save(vlm_path)
    return vlm_path


def draw_ocr_vis(crop_path: Path, ocr_payload: Dict[str, Any], out_path: Path) -> None:
    """调试叠框图（Viewer 可选）；VLM 输入见 prepare_vlm_input_image。"""
    img = Image.open(crop_path).convert("RGB")
    draw = ImageDraw.Draw(img)
    font = _resolve_font(13)
    img_w, img_h = img.size
    for ln in ocr_payload.get("lines") or []:
        box = ln.get("box_crop")
        if not isinstance(box, list) or len(box) != 4:
            continue
        x1, y1, x2, y2 = [float(v) for v in box]
        draw.rectangle([x1, y1, x2, y2], outline=(0, 180, 0), width=2)
        raw_text = str(ln.get("text") or "")
        tag = f"{ln.get('index')}:{raw_text[:16]}"
        tx = max(0.0, x1)
        ty = max(0.0, y1 - 16)
        tb = _text_bbox(draw, tag, font)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        if tx + tw > img_w:
            tx = max(0.0, img_w - tw - 2)
        if ty < 0:
            ty = y2 + 2
        if ty + th > img_h:
            ty = max(0.0, y1 - th - 2)
        draw.rectangle([tx - 1, ty - 1, tx + tw + 2, ty + th + 1], fill=(255, 255, 255))
        draw.text((tx, ty), tag, fill=(200, 0, 0), font=font)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)


def _ocr_lines_for_prompt(lines: List[Dict[str, Any]], max_lines: int = 300) -> str:
    """供 VLM 使用的精简 OCR：i=行号, t=文本, b=裁片内像素框。"""
    compact = []
    for ln in (lines or [])[:max_lines]:
        box = ln.get("box_crop")
        if not isinstance(box, list) or len(box) != 4:
            continue
        compact.append(
            {
                "i": ln.get("index"),
                "t": ln.get("text"),
                "b": [round(float(v), 1) for v in box],
            }
        )
    return json.dumps(compact, ensure_ascii=False, separators=(",", ":"))


_DUAL_PANEL_DESC = (
    "输入图像为 **左右等宽拼接双面板**（同一裁片尺寸）：\n"
    "  - **左栏「原图」**：区域原始切图；**所有输出文本以左栏为准**。\n"
    "  - **右栏「OCR参考」**：白底 OCR 同布局复原；绿框内 `[i]文本`，i 为 OCR 行号，**仅供对照参考**。\n"
    "  - 右栏 OCR 与 JSON 的 t 字段 **可能有误**（漏字、粘连、符号错误等）；"
    "你应在输出中 **自行纠正** 为左栏真实文字，**不必**与 OCR 原文一致。\n"
    "  - ocr_line_indices 仅用于 **定位**（指向内容来源的 OCR 行 i），与纠正后的文本可以不一致。\n"
)

_CROP_PANEL_DESC = (
    "输入图像为区域 **原图切图**（无右侧 OCR 复原面板）。\n"
    "  - **所有输出文本以原图为准**。\n"
    "  - 附加 OCR JSON 的 t 字段 **可能有误**（漏字、粘连、符号错误等）；"
    "你应在输出中 **自行纠正** 为原图真实文字，**不必**与 OCR 原文一致。\n"
    "  - ocr_line_indices 仅用于 **定位**（指向 OCR 行 i），与纠正后的文本可以不一致。\n"
)

_CROP_ONLY_PANEL_DESC = (
    "输入图像为区域 **原图切图**（无 OCR 复原面板、无 OCR JSON）。\n"
    "  - **所有输出文本以原图为准**；只负责语义结构化（KV / 表行 / 技术要求句）。\n"
    "  - **禁止输出** ocr_line_indices / box / 坐标；定位由后端根据 OCR 结果自动匹配。\n"
)

_CROP_ONLY_PANEL_DESC_WITH_FEWSHOT = (
    "本请求含 **区域提示样例图 + 待抽取原图切图**（均无 OCR 复原面板、无 OCR JSON）。\n"
    "  - **前若干张**仅为版式/区域参考，禁止抄写其上文字。\n"
    "  - **最后一张**才是待抽取裁片；**所有输出文本只以最后一张为准**。\n"
    "  - 只负责语义结构化（KV / 表行 / 技术要求句）。\n"
    "  - **禁止输出** ocr_line_indices / box / 坐标；定位由后端根据 OCR 结果自动匹配。\n"
)


def structure_extract_mode() -> str:
    """Stage4b 结构化抽取模式：grounded | crop_only。

    - grounded：切图(+可选双面板) + OCR JSON prompt（现状路径 B / 双面板实验）
    - crop_only：仅切图，VLM 纯视觉结构化，坐标 OCR 文本后匹配
    """
    m = str(os.environ.get("PDF_STRUCTURE_EXTRACT_MODE") or "grounded").strip().lower()
    if m in {"crop_only", "crop-only", "crop", "vision_only", "vision-only"}:
        return "crop_only"
    return "grounded"


def is_crop_only_structure_extract() -> bool:
    return structure_extract_mode() == "crop_only"


def resolve_stage4b_vlm_options(
    tags: List[str],
    *,
    region_type: str,
) -> Dict[str, Any]:
    """Stage4b VLM 输入策略：grounded(+可选双面板) vs crop_only。"""
    mode = structure_extract_mode()
    crop_only = mode == "crop_only"
    use_dual = False if crop_only else needs_dual_panel(tags, region_type=region_type)
    if crop_only:
        vlm_image = "crop_only"
    elif use_dual:
        vlm_image = "dual_panel"
    else:
        vlm_image = "crop"
    return {
        "structure_extract_mode": mode,
        "crop_only": crop_only,
        "use_dual_panel": use_dual,
        "vlm_image": vlm_image,
    }

# table 裁片语义标签（打标仅针对 table；note 固定为技术要求）
# 细标签含充实度/续列；组内互斥；合并/抽取字段仍用粗标签 title_block/bom/revisions
TAG_TITLE = "title_block"
TAG_BOM = "bom"
TAG_BOM_HEADER_ONLY = "bom_header_only"
TAG_BOM_BODY_ONLY = "bom_body_only"
TAG_REVISIONS = "revisions"
TAG_REVISIONS_HEADER_ONLY = "revisions_header_only"
TAG_ADDITIONAL = "additional_block"
TAG_OTHER = "other"
TAG_TECH = "technical_requirements"

TABLE_CONTENT_TAGS = (TAG_TITLE, TAG_BOM, TAG_REVISIONS, TAG_ADDITIONAL)

TABLE_FINE_TAGS = (
    TAG_TITLE,
    TAG_REVISIONS,
    TAG_BOM,
    TAG_BOM_BODY_ONLY,
    TAG_ADDITIONAL,
    TAG_OTHER,
)

TABLE_EXTRACT_TAGS = (
    TAG_TITLE,
    TAG_REVISIONS,
    TAG_BOM,
    TAG_BOM_BODY_ONLY,
    TAG_ADDITIONAL,
)

TAGS_NEED_DUAL_PANEL = frozenset({TAG_REVISIONS, TAG_BOM, TAG_BOM_BODY_ONLY})

_BOM_GROUP = (TAG_BOM, TAG_BOM_BODY_ONLY)

EXTRACT_PASS_ORDER = (
    (TAG_REVISIONS, (TAG_REVISIONS, TAG_REVISIONS_HEADER_ONLY)),
    (TAG_BOM, (TAG_BOM, TAG_BOM_BODY_ONLY, TAG_BOM_HEADER_ONLY)),
    (TAG_TITLE, (TAG_TITLE,)),
    (TAG_ADDITIONAL, (TAG_ADDITIONAL,)),
)

_TAG_ALIASES = {
    "title": TAG_TITLE,
    "title_block": TAG_TITLE,
    "标题栏": TAG_TITLE,
    "bom": TAG_BOM,
    "明细栏": TAG_BOM,
    "明细表": TAG_BOM,
    "parts_list": TAG_BOM,
    # 废弃：明细仅表头 → 明细栏
    "bom_header_only": TAG_BOM,
    "明细仅表头": TAG_BOM,
    "仅明细表头": TAG_BOM,
    "bom_body_only": TAG_BOM_BODY_ONLY,
    "明细续列": TAG_BOM_BODY_ONLY,
    "明细仅表体": TAG_BOM_BODY_ONLY,
    "revision": TAG_REVISIONS,
    "revisions": TAG_REVISIONS,
    "变更栏": TAG_REVISIONS,
    "变更区": TAG_REVISIONS,
    # 废弃：变更仅表头 → 变更栏
    "revisions_header_only": TAG_REVISIONS,
    "变更栏仅表头": TAG_REVISIONS,
    "仅变更表头": TAG_REVISIONS,
    "变更仅表头": TAG_REVISIONS,
    "additional_block": TAG_ADDITIONAL,
    "additional": TAG_ADDITIONAL,
    "peripheral": TAG_ADDITIONAL,
    "附加栏": TAG_ADDITIONAL,
    "other": TAG_OTHER,
    "杂质": TAG_OTHER,
    "无关": TAG_OTHER,
    "unknown": TAG_OTHER,
}


def _collapse_mutex_group(tags: List[str], group: Tuple[str, ...]) -> List[str]:
    present = [t for t in group if t in tags]
    if len(present) <= 1:
        return tags
    keep = present[0]
    drop = set(group) - {keep}
    return [t for t in tags if t not in drop]


def normalize_table_tags(raw: Any) -> List[str]:
    """规范化 VLM 打标结果 → 细化 tags（可含充实度 / 续列 / 附加栏）。

    - 保留 title_block / revisions / bom / bom_body_only /
      additional_block / other（历史 bom_header_only、revisions_header_only 并入粗标签）
    - 明细组互斥（优先级见 _BOM_GROUP）
    - 与内容标签并存时去掉 other；空 → [other]
    - 若同时出现三块粗内容与 additional_block，保留粗内容（同裁片极少并存）
    """
    candidates: List[Any] = []
    if isinstance(raw, dict):
        for key in ("tags", "labels", "contents", "regions", "类型"):
            if key in raw:
                val = raw.get(key)
                candidates = val if isinstance(val, list) else [val]
                break
        else:
            for k, v in raw.items():
                if v in (True, 1, "1", "true", "yes", "是"):
                    candidates.append(k)
                elif isinstance(v, str) and v.strip():
                    candidates.append(k)
    elif isinstance(raw, list):
        candidates = raw
    elif isinstance(raw, str):
        candidates = re.split(r"[,，;；|\s]+", raw)

    ordered: List[str] = []
    for item in candidates:
        raw_s = str(item or "").strip()
        if not raw_s:
            continue
        mapped = _TAG_ALIASES.get(raw_s.lower()) or _TAG_ALIASES.get(raw_s)
        if not mapped:
            continue
        if mapped not in ordered:
            ordered.append(mapped)

    ordered = _collapse_mutex_group(ordered, _BOM_GROUP)

    classic = [t for t in ordered if t in TABLE_EXTRACT_TAGS and t != TAG_ADDITIONAL]
    if classic:
        return classic
    if TAG_ADDITIONAL in ordered:
        return [TAG_ADDITIONAL]
    if TAG_OTHER in ordered:
        return [TAG_OTHER]
    return [TAG_OTHER]


def coarse_tags_for_result(tags: List[str]) -> List[str]:
    """细 tags → 结果字段粗标签（title_block / bom / revisions / additional_block）。"""
    out: List[str] = []
    for t in tags or []:
        if t == TAG_TITLE and TAG_TITLE not in out:
            out.append(TAG_TITLE)
        elif t in (TAG_BOM, TAG_BOM_HEADER_ONLY, TAG_BOM_BODY_ONLY) and TAG_BOM not in out:
            out.append(TAG_BOM)
        elif t in (TAG_REVISIONS, TAG_REVISIONS_HEADER_ONLY) and TAG_REVISIONS not in out:
            out.append(TAG_REVISIONS)
        elif t == TAG_ADDITIONAL and TAG_ADDITIONAL not in out:
            out.append(TAG_ADDITIONAL)
    return out


def extract_passes_for_tags(tags: List[str]) -> List[str]:
    """按固定顺序返回本裁片需要的抽取轮（粗 key）。"""
    passes: List[str] = []
    for coarse, group in EXTRACT_PASS_ORDER:
        if any(t in (tags or []) for t in group):
            passes.append(coarse)
    return passes


def tags_need_dual_panel(tags: List[str]) -> bool:
    """标签层面：变更有内容 / 明细有内容 / 续列 才「适合」双面板（仍受总开关约束）。"""
    return any(t in TAGS_NEED_DUAL_PANEL for t in (tags or []))


def needs_dual_panel(
    tags: Optional[List[str]] = None,
    *,
    region_type: str = "",
) -> bool:
    """是否把双面板送给 VLM（对齐 DWG 路径 B）。

    - 默认 False：只用原切图 + OCR JSON；``*_ocr_panel.png`` 仍落盘给人看。
    - 回滚实验：环境变量 ``PDF_USE_DUAL_PANEL=1``（或 yaml ``pipeline.use_dual_panel: true``）
      时，对命中 ``tags_need_dual_panel`` 的 table 开启双面板。
    - note 始终 False。
    """
    if str(region_type or "").strip().lower() == "note":
        return False
    flag = os.environ.get("PDF_USE_DUAL_PANEL", "").strip().lower()
    if flag not in {"1", "true", "yes", "on"}:
        return False
    return tags_need_dual_panel(list(tags or []))


def table_tags_need_extract(tags: List[str]) -> bool:
    """纯 other（或无内容标签）时跳过结构化抽取。"""
    return any(t in TABLE_EXTRACT_TAGS for t in (tags or []))


def build_table_tag_vlm_prompt(
    page_1based: int,
    total_pages: int,
    ocr_lines: Optional[List[Dict[str, Any]]] = None,
    crop_meta: Optional[Dict[str, Any]] = None,
    *,
    fewshot_captions: Optional[List[Dict[str, Any]]] = None,
    rejudge_hints: Optional[List[str]] = None,
) -> str:
    """table 裁片打标：只判断含哪些语义区域（含充实度），不做字段抽取。"""
    _ = crop_meta
    lines = ocr_lines or []
    ocr_block = ""
    if lines:
        ocr_json = _ocr_lines_for_prompt(lines, max_lines=80)
        ocr_block = (
            f"\nOCR 摘要（{min(len(lines), 80)} 行，弱参考，以图为准）：\n{ocr_json}\n"
        )
    fewshot_block = ""
    try:
        from text_extract_service.pipeline.table_tag_fewshot import format_fewshot_prompt_block

        fewshot_block = format_fewshot_prompt_block(fewshot_captions or [])
    except Exception:
        fewshot_block = ""
    rejudge_block = ""
    if rejudge_hints:
        try:
            from text_extract_service.pipeline.table_tag_postprocess import (
                format_rejudge_prompt_block,
            )

            rejudge_block = format_rejudge_prompt_block(rejudge_hints)
        except Exception:
            rejudge_block = ""
    query_hint = (
        "输入图像的**最后一张**是待判定 table 裁片；请只对它打标。\n"
        if fewshot_block
        else "当前输入图像是一块 **table** 裁片原图。\n"
    )
    return (
        f"当前为第 {page_1based}/{total_pages} 页。"
        f"{query_hint}"
        "（打标阶段无 OCR 复原图，请直接看图中表头与版式）。\n"
        "角色：机械工程图纸版面分析员。\n\n"
        f"{fewshot_block}"
        f"{rejudge_block}"
        "任务：**只做内容打标**，判断本裁片包含哪些语义区域（可多选）。\n\n"
        "【推理步骤 — 请按序思考，结论写入 reason】\n"
        "  1) 空间位置：该裁片更像右下标题区、标题上方明细区、左侧续列，还是图框外竖条？\n"
        "  2) 表头语义：是否出现图名/图号/签署格、变更列表头、序号/名称/数量/材料明细表头？\n"
        "  3) 复合结构：裁片内是否上下/左右粘连了两个及以上功能区（尤其标题+变更）？\n"
        "  4) 最终决策：输出 tags；reason 用一两句概括上述要点。\n\n"
        "可选标签（只用英文 key）：\n"
        "  - title_block：标题栏（图名/图号/比例/重量/材料、签名栏等）。有即标，二值即可。\n"
        "  - revisions：变更栏（有表头或有数据一律标；**空表头也算变更区存在**）。\n"
        "  - bom：明细主列（有表头，通常在标题栏正上方；可有数据行，"
        "或仅有表头无零件行也标 bom，不要另造标签）。\n"
        "  - bom_body_only：明细**续列**——无表头、只有表体，常在主列左侧且底边与主列平齐。\n"
        "  - additional_block：附加栏（GB/T 17825.2）。常为图框外左缘/左下**竖向窄条、一列格子**；"
        "内容多为借(通)用件登记、旧底图总号、底图总号、签字、日期，"
        "或设计/校对/审核/工艺/标准/批准等签署格。\n"
        "  - other：以上皆不是\n\n"
        "【互斥】同一裁片：bom 与 bom_body_only 只选最贴切的一个；"
        "additional_block 与 title_block/bom/revisions 一般不同选"
        "（版面检测通常把标题栏与附加栏裁成两个独立 table）。\n"
        "【共存】title_block 可与变更/明细标签同选（一块裁片可同时含三者）。\n\n"
        "【附加栏判定 — 严格】\n"
        "  1) 形态：多为竖向、单列格子；勿因字段名与标题栏签名相同就并入 title_block。\n"
        "  2) 位置：常见图框外左缘/左下；同页另有更大标题栏网格时，左缘窄竖条优先 additional_block。\n"
        "  3) 字段可同名：设计/校对/审核等也可出现在 title_block，靠「独立裁片语义」区分，不靠字段名互斥。\n"
        "  4) 能识别为附加栏 → 标 additional_block，不要标 other。\n\n"
        "【明细栏判定 — 严格】\n"
        "  1) 表头关键字：通常含 序号、图号或标准号（或代号）、名称、数量、材料、重量、备注。"
        "**若缺少「数量」与「材料」两列，大概率不是 bom**。\n"
        "  2) 表头位置：带「序号、名称」的表头行 **一定在表格最底部**（颠倒表）。\n"
        "  3) 生长方向：数据由下往上；序号底小顶大。\n"
        "  4) 左侧续列无表头、仅有内容 → 标 bom_body_only（不要标 other，也不要标 bom）。\n"
        "  5) 禁止标 bom 的杂项：管口表、接管表、法兰表、材料汇总、参数表、焊缝表等。\n\n"
        "【标题栏 / 签名栏 / 变更栏 — 必须先认】\n"
        "  - **禁止把标题栏标成 other**：裁片内出现图名/图号/比例/重量/材料，"
        "或设计/制图/校对/审核/工艺/标准/批准等签署格网 → **必须**标 title_block"
        "（可再叠加变更/明细标签），**绝不可**只标 other。\n"
        "  - 标题栏内的签名格属 title_block，不是 revisions，也不是 additional_block。\n"
        "  - 有变更表头或数据一律 → revisions（空表头也算变更区存在）；与 title_block 同裁片时常同选。\n"
        "  - 右下裁片**可能**同时含 title_block + revisions，"
        "以及**上方**明细主列（bom）；三者是否同现必须看图，禁止默认全选。\n"
        "  - **禁止**：因变更表头与标题栏「粘连/同属一块裁片」而只标 title_block、省略 revisions。"
        "只要裁片内可见变更表头列，就必须与 title_block 同选。\n"
        "  - **禁止默认加 bom**：仅见标题栏+变更表头、上方没有「序号/名称/数量/材料」明细表头时，"
        "**不要**标 bom。\n\n"
        "【杂质 / other — 仅限明确杂表】\n"
        "仅当裁片**明显不是**标题栏/变更栏/明细栏/附加栏时才标 other。"
        "符合下列且**同时没有**图名图号/签署格网等标题栏特征 → **只标 other**：\n"
        "  1) 技术参数表、齿轮/链轮参数表：主体字段为 模数、齿数、齿形角、齿顶高系数、"
        "节距、滚子直径、齿根距、齿槽开口、压力角 等；\n"
        "  2) 管口表、接管表、法兰表、材料汇总、焊缝表、孔表等业务附表；\n"
        "  3) 纯「参数名|符号|数值」小格网，且无图名图号、无变更表头、无明细表头。\n"
        "注意：大块右下格网含零件名称+图号+签名栏 = 标题栏，**不是**杂质；"
        "不要因为「看起来像普通表格」就标 other。\n\n"
        "规则：先按定义识别 title_block / revisions / bom / additional_block；"
        "只有明确杂表才标 other。只输出 JSON。\n"
        f"{ocr_block}\n"
        "输出示例：\n"
        '{"tags":["title_block","revisions"],'
        '"reason":"右下标题栏+空变更表头，有图名图号与签署格，上方无明细故不标 bom"}\n'
        '{"tags":["title_block","revisions","bom"],'
        '"reason":"右下标题+空变更，上方确有序号/名称/数量/材料明细主列"}\n'
        '{"tags":["bom_body_only"],"reason":"左侧续列无表头仅表体"}\n'
        '{"tags":["additional_block"],"reason":"图框外左缘竖条，底图总号与签署格"}\n'
        '{"tags":["other"],"reason":"齿轮参数表（模数/齿数/节距），无图名图号签署栏"}\n'
        '{"tags":["other"],"reason":"管口表，缺数量/材料列"}'
    )


def build_table_grounded_vlm_prompt(
    page_1based: int,
    total_pages: int,
    ocr_lines: List[Dict[str, Any]],
    crop_meta: Dict[str, Any],
    tags: Optional[List[str]] = None,
    *,
    bom_header_hint: Optional[Sequence[str]] = None,
    use_dual_panel: bool = False,
    crop_only: bool = False,
    fewshot_captions: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """按打标结果只抽取对应块；细标签先映射粗字段；tags 为空时默认三块全抽。

    ``bom_header_hint``：跨裁片续列时注入主列表头，强制用这些 key（禁止把单元格值当 key）。
    ``use_dual_panel``：True 时提示词按双面板描述；仅 ``crop_only=False`` 时生效。
    ``crop_only``：True 时不附 OCR JSON、不要求 VLM 输出 ocr_line_indices（后端 OCR 文本匹配绑框）。
    ``fewshot_captions``：区域提示图说明（与 image_uris 前缀一一对应）。
    """
    fewshot_block = ""
    if fewshot_captions:
        try:
            from text_extract_service.pipeline.structure_extract_fewshot import (
                format_structure_extract_fewshot_prompt_block,
            )

            fewshot_block = format_structure_extract_fewshot_prompt_block(fewshot_captions)
        except Exception:
            fewshot_block = ""
    wanted = coarse_tags_for_result(tags or []) if tags else list(TABLE_CONTENT_TAGS)
    wanted = [t for t in wanted if t in TABLE_CONTENT_TAGS]
    if not wanted:
        wanted = list(TABLE_CONTENT_TAGS)
    ocr_json = _ocr_lines_for_prompt(ocr_lines)
    _ = crop_meta
    fine_tags = list(tags or [])
    is_bom_body_only = TAG_BOM_BODY_ONLY in fine_tags and TAG_BOM not in fine_tags
    if crop_only:
        panel_desc = (
            _CROP_ONLY_PANEL_DESC_WITH_FEWSHOT if fewshot_block else _CROP_ONLY_PANEL_DESC
        )
        image_lang_ref = "原图（最后一张）" if fewshot_block else "原图"
    else:
        panel_desc = _DUAL_PANEL_DESC if use_dual_panel else _CROP_PANEL_DESC
        if fewshot_block:
            panel_desc = (
                "本请求前若干张为区域提示样例（禁止抄写文字）；**最后一张**为待抽取裁片。\n"
                + panel_desc
            )
        image_lang_ref = "左栏原图" if use_dual_panel else "原图"

    row_schema = "{label, value}" if crop_only else "{label, value, ocr_line_indices}"
    idx_line = "" if crop_only else (
        "     - ocr_line_indices：须覆盖本条 **label 与 value** 各自对应的 OCR 行（**可多行**）；"
        "一侧字段也可能对应多个 OCR id（例：格内「质量」+「weight」→ 两个 id 都写入）。"
        "两侧都有时禁止只填 value 一侧。例：比例+1:5 → [比例行i, 1:5行j]。\n"
    )
    idx_line_page = "" if crop_only else (
        "     - 【页次 — 定位】ocr_line_indices 与 key 固定无关："
        "若 OCR 把「第」「张」分成两行 → 两个 id 都写入；"
        "若整格是「第1张」「共 张」「第  张」等一行 → 写该行一个 id 即可；"
        "有页码数字行时一并写入。\n"
    )
    bom_idx = "" if crop_only else '     - 每行附加 "ocr_line_indices": [i,...]。'
    rev_idx = "缺列 → null。" if crop_only else '缺列 → null；附 "ocr_line_indices"。'
    rev_header_json = (
        '{"_header_only":true,"_headers":["标记","处数",...]}'
        if crop_only
        else '{"_header_only":true,"_headers":["标记","处数",...],"ocr_line_indices":[表头行]}'
    )
    add_idx = "" if crop_only else (
        "     - ocr_line_indices：须覆盖本条 label 与 value 各自对应的 OCR 行（可多行）；"
        "仅定位用，可与纠正后的文字不一致。"
    )

    sections: List[str] = []
    example_parts: List[str] = []
    n = 1
    if TAG_TITLE in wanted:
        has_revisions = TAG_REVISIONS in wanted or any(
            t in (TAG_REVISIONS, TAG_REVISIONS_HEADER_ONLY) for t in fine_tags
        )
        title_extra = ""
        if has_revisions:
            title_extra = (
                "\n     - 【同裁片含变更栏 — 强制】标记/处数/分区/更改文件号/签字/签名/年月日/日期/修改标记"
                " 等**变更列表头不得写入 title_block**（哪怕值为空）；它们只属于 revisions。"
                "职务签名格（设计/制图/校对…）仅当位于标题栏姓名日期网格时才可写入 title_block。\n"
            )
        sections.append(
            f"  {n}. **title_block**（标题栏）：数组，每项 {row_schema}。\n"
            "     - label、value **均允许为 null**；可以只有 label、只有 value、或两者都有。\n"
            "     - **严禁臆造**：图上格子里**没有印出**的字段名，一律不要写 label（没有就是没有）；"
            "禁止凭常识补「设计/校对/审核/批准/材料/图名」等空壳键。"
            "只有取值 → label=null 只输出 value；只有字段名 → value=null 只输出 label。"
            "裁片内可见字段尽量抽全，禁止默认可省略。\n"
            "     - 【汉字排版空隙】格内汉字常因撑格被拉开（如「批　准」「图　样　标　记」），"
            "**输出时去掉字间空格**，写成正常连续词（「批准」「图样标记」「重量」）；"
            "不要把排版空隙写成空格字符。\n"
            + (
                "     - 【键值角色 — 强制】**label=字段名**（图上**实际印出**的格名）；"
                "**value=格内填写内容**（图号串、零件名、材料牌号如 Q235-A、公司名、人名、数字等）。\n"
                "     - **禁止**把填写内容写进 label：材料牌号、图号、图名、公司名、人名等一律是 value。"
                "若看不清字段名 → **label=null、只输出 value**（缺的是 k，不是 v）；"
                "禁止把 value 误当成 label 再让 value=null。\n"
                if crop_only
                else (
                    "     - 无法判断是字段名还是取值时：能确定的部分填入，另一部分 null，**仍须输出该条**；"
                    "仍禁止编造图上不存在的字段名。\n"
                )
            )
            + idx_line
            + "     - 【页次】图上出现「第 … 张/页」「共 … 张/页」时，**各写一行 KV**："
            "label 按图上用词写成 **「第张」/「第页」/「共张」/「共页」**（去掉字间空格，张与页勿混用）；"
            "value 为中间页码；**格内空白 → value=null，禁止臆造 1、2 等页码**。"
            "若**同一格子**里同时印有「第」与「共」（上下叠或并排），须**拆成两行**，不要合成「共张第页」一行。"
            "图上没有页次格则不要编造。**禁止**拆成 label=第/共/张/页 的碎条。\n"
            + idx_line_page
            + "     - 【签名栏 — 属于 title_block】标题栏内**仅当图上印出**职务格时才输出"
            "（设计/制图/校对/审核/工艺/标准化/批准/审定 等）："
            "职务名为 label；姓名或日期为 value，**空格仍输出 value=null**。"
            "**禁止**按标准职称表凭空补全未印出的职务。"
            "若职务旁/下方印有「日期」格（哪怕为空），输出 label=日期、value 可为 null。"
            "「阶段标记」按图上原文，不要缩成「阶段」。\n"
            "     - 【图样标记】仅对应印有「图样标记」字样及其**正下方空格**；"
            "空格 → value=null。**禁止**把旁侧图号串、零件名填进「图样标记」。\n"
            "     - 【图名/图号/材料 — 无字段名则 label=null】零件名、图号串、材料牌号（如 HT200、Q235-A）、公司名、如「复合件」："
            "若旁侧**没有印出**「名称/图名/图号/材料」等字段名，**必须** label=null、只输出 value；"
            "禁止把牌号/零件名本身写成 label，也禁止凭常识补「名称」「材料」空壳键。\n"
            "     - 【禁止混入明细表头】序号/代号/名称/数量/材料/单件重量/总计重量/备注 等明细列表头"
            "若出现在本裁片且属于上方明细表，**不要**写入 title_block（留给 bom）。\n"
            "     - 【勿混入附加栏】借(通)用件登记、旧底图总号、底图总号等档案格，"
            "以及图框外左缘独立竖条上的签署格，属于 additional_block，**不要**写入 title_block"
            "（本裁片若仅为标题栏大网格则忽略左缘竖条，那是另一块裁片）。\n"
            "     - 【与变更栏分离】变更栏是**横向多列表头**"
            "（标记|处数|分区|更改文件号|签名|年月日，或 标记|修改标记|批准|审核|设计|年、月、日）；"
            "列名「签名/（签名）/年月日/（年月日）」属 revisions，**禁止**写入 title_block。"
            "签名栏职务与变更栏同名词（如批准/审核/设计）时：看版式——"
            "职务+姓名日期网格 → title_block；横向变更列表头 → revisions。"
            + title_extra
        )
        if crop_only:
            example_parts.append(
                '"title_block":[{"label":"设计","value":null},'
                '{"label":"日期","value":null},'
                '{"label":"图样标记","value":null},'
                '{"label":"比例","value":"1:5"},'
                '{"label":null,"value":"上法兰盘"},'
                '{"label":null,"value":"Q235-A"},'
                '{"label":null,"value":"D05.00-01/1"},'
                '{"label":"第张","value":null},'
                '{"label":"共张","value":null},'
                '{"label":"批准","value":null}]'
            )
        else:
            example_parts.append(
                '"title_block":[{"label":"设计","value":"王昌领","ocr_line_indices":[3,4]},'
                '{"label":"比例","value":"1:5","ocr_line_indices":[7,8]},'
                '{"label":"第张","value":"1","ocr_line_indices":[10,11]},'
                '{"label":"共张","value":"2","ocr_line_indices":[12,13]},'
                '{"label":"批准","value":null,"ocr_line_indices":[6]}]'
            )
        n += 1
    if TAG_BOM in wanted:
        bom_lines = [
            f"  {n}. **bom**（明细表/零件清单）：对象数组，每行以表头原文为 key。\n"
            "     - 表头多在表格**最底部**；数据由下往上，序号列连续正整数（底小顶大）。\n"
            "     - 仅抽取零件数据行；表头行本身不输出；输出顺序建议自下而上（序号升序亦可）。\n"
            "     - **输出所有零件数据行**（含空行、部分填写的行）；某列无内容 → null。"
            "裁片内可见的数据行尽量抽全，禁止默认可省略。\n"
            "     - 【多层表头 · 必守】上下两行对应一列时：**子列（窄格，靠数据侧）在前 + 共用父列（宽格）在后** 拼接成完整 key，"
            "并保留父列上的单位/括号原文；**禁止臆造「单件/总计」等图上没有的字**。\n"
            "       例：上层「单」「总」，下层共用「质量(Kg)」→ **「单质量(Kg)」「总质量(Kg)」**；\n"
            "       例：上层「单件」「总计」，下层共用「重量」→ **「单件重量」「总计重量」**；\n"
            "       例：上层「单重」「总重」，下层共用「重量」→ **「单重重量」「总重重量」**"
            "（不要写成「单件重量/总计重量」）。\n"
            "       ★ 高频易漏：表头区常出现「单重|总重」横排 + 下方横跨一格「重量」"
            "（OCR 可能把父格读成单独的「重」或「重量」）。"
            "**只要能看到共用父格「重/重量」**，key 必须是 **「单重重量」「总重重量」**，"
            "禁止只输出「单重」「总重」。\n"
            "       例：表头只有单行「单重」「总重」（整段抬头区完全看不到「重量/重」父格）→ key 才是 **「单重」「总重」**，勿再拼「重量」。\n"
            "       一格内竖排两字（如「总」在上「重」在下）仍是**一列**，key=「总重」，禁止拆成两列。\n"
            "       禁止只输出「单/总」；禁止丢弃共用行的「质量/重量/(Kg)」；"
            "禁止把「总重」擅自改成「总计重量」、把「单重」擅自改成「单件重量」。\n"
            "     - 【列序 · 必守】从左到右与图上表头一致；常见尾列顺序为"
            "… → **单*重量/单重** → **总*重量/总重** → **备注（通常最右）**。"
            "禁止把「备注」插到重量列中间或提到总重之前。\n"
            "     - 左侧续列无表头时，仍按主表明细列名对齐填写。\n"
            "     - 若实际是管口表/参数表等（缺数量+材料等）→ 输出 \"bom\":[]。\n"
            + bom_idx
        ]
        if is_bom_body_only or bom_header_hint:
            hint_keys = [str(x) for x in (bom_header_hint or []) if str(x).strip()]
            if hint_keys:
                bom_lines.append(
                    "\n     - 【跨裁片续列 — 强制】本裁片常无表头。JSON key **必须严格使用**下列主列表头"
                    f"（按列对齐，勿增删改名）：{json.dumps(hint_keys, ensure_ascii=False)}。\n"
                    "     - **禁止**用单元格里的序号/图号/零件名/重量数值等当作 key。"
                )
            else:
                bom_lines.append(
                    "\n     - 【续列】本裁片可能无表头；key 须用常见明细列名"
                    "（序号/图号或标准号/名称/材料/数量/重量/备注等），禁止用单元格数值当 key。"
                )
        sections.append("".join(bom_lines))
        example_parts.append('"bom":[]')
        n += 1
    if TAG_REVISIONS in wanted:
        sections.append(
            f"  {n}. **revisions**（变更栏）：对象数组，表头 key 与图上列名一致。\n"
            "     - 变更栏常在标题栏旁侧或上方；列名行可能在变更区底部或顶部。\n"
            "     - 【多层表头】若两列共用下一行父标题，同样「子列+父列」拼接"
            "（如「单重」+「重量」→「单重重量」），勿拆成两行无关列名，勿改写成「单件重量」。\n"
            "     - **有实质变更内容**：只输出数据行（禁止把表头当数据行）；"
            "可见格必须输出，禁止默认可省略；"
            + rev_idx + "\n"
            "     - **无实质变更内容（仅有表头）**：**禁止**只交空数组 [] 了事；"
            f"必须输出 **恰好 1 条** ``{rev_header_json}``，"
            "``_headers`` 须与图上真实列名一致（含多层拼接规则）。"
            "**禁止**输出各列为 null 的假数据行。"
        )
        if crop_only:
            example_parts.append(
                '"revisions":[{"_header_only":true,"_headers":["标记","处数","更改文件号","签字","日期"]}]'
            )
        else:
            example_parts.append(
                '"revisions":[{"_header_only":true,"_headers":["标记","处数","更改文件号","签字","日期"],'
                '"ocr_line_indices":[0]}]'
            )
        n += 1
    if TAG_ADDITIONAL in wanted:
        sections.append(
            f"  {n}. **additional_block**（附加栏）：数组，每项 {row_schema}。\n"
            "     - 本裁片已由上游打标为附加栏（图框外左缘/左下竖向窄条、一列格子为主，GB/T 17825.2）。\n"
            "     - **输出裁片内全部可见字段行**（自上而下或按图上顺序均可）；不要漏行。\n"
            "     - label、value **均允许为 null**；可以只有 label、只有 value、或两者都有。\n"
            "     - 【档案类常见 label】借(通)用件登记、旧底图总号、底图总号、签字、日期等；"
            "图上怎么印就怎么写 label，禁止翻译或改写成别的叫法。\n"
            "     - 【签署类常见 label】设计、校对、审核、工艺、标准、标准化、批准等；"
            "即使与标题栏职务同名，本裁片仍全部写入 additional_block，**禁止**输出 title_block 字段。\n"
            "     - 右列空格 → value=null，仍须输出该条（保留 label）。\n"
            "     - **严禁臆造**：图上没有印出的字段名不要补 label。\n"
            + (add_idx or "")
        )
        if crop_only:
            example_parts.append(
                '"additional_block":['
                '{"label":"借(通)用件登记","value":null},'
                '{"label":"旧底图总号","value":null},'
                '{"label":"底图总号","value":null},'
                '{"label":"签字","value":null},'
                '{"label":"日期","value":null}]'
            )
        else:
            example_parts.append(
                '"additional_block":['
                '{"label":"借(通)用件登记","value":null,"ocr_line_indices":[0]},'
                '{"label":"旧底图总号","value":null,"ocr_line_indices":[1]},'
                '{"label":"底图总号","value":null,"ocr_line_indices":[2]},'
                '{"label":"签字","value":null,"ocr_line_indices":[3]},'
                '{"label":"日期","value":null,"ocr_line_indices":[4]}]'
            )
        n += 1

    tag_hint = "、".join(wanted)
    duty = (
        "  - 你只负责 **语义结构化**（KV / 表行 / 表头占位）。\n"
        "  - **禁止输出** ocr_line_indices / box / 坐标；后端会按 OCR 文本自动绑框。\n"
        if crop_only
        else (
            "  - 你只负责 **语义结构化** 与 **ocr_line_indices**（定位用）。\n"
            "  - **禁止输出** box_page_norm / box / 任何坐标字段；坐标由后端根据 ocr_line_indices 绑定。\n"
        )
    )
    complete = (
        "  - 标题栏：只输出图上**真实印出**的字段；图上没有的键不要编；"
        "汉字撑格空隙不要写成空格；材料牌号/图号/图名/公司名等是 value 不是 label；"
        "看不清字段名时 label=null 只出 value；可见字段尽量抽全；"
        "签名栏只输出印出的职务/日期格（空 value 也要）；变更列表头勿入 title；"
        "图样标记空格勿填图号；页次勿拆碎条、空格勿填假页码。\n"
        "  - 附加栏：输出本裁片全部可见行；空 value 仍保留 label；禁止写入 title_block。\n"
        "  - 明细栏：可见数据行尽量抽全；某列空 → null。\n"
        if crop_only
        else (
            "  - 标题栏（含签名栏）：只输出图上**真实印出**的字段；图上没有的键不要编；"
            "汉字撑格空隙不要写成空格；ocr_line_indices 须覆盖 label+value；可见字段尽量抽全；"
            "签名栏只输出印出的职务/日期格（空 value 也要）；变更列表头勿入 title；"
            "图样标记空格勿填图号；页次勿拆碎条、空格勿填假页码。\n"
            "  - 附加栏：输出本裁片全部可见行；空 value 仍保留 label；禁止写入 title_block。\n"
            "  - 明细栏：可见数据行尽量抽全；某列空 → null。\n"
        )
    )
    ocr_block = "" if crop_only else (
        "附加 OCR JSON：i=行号, t=文本（**仅供参考，输出时可纠正**）, b=裁片像素框。\n\n"
    )
    ocr_tail = "" if crop_only else (
        f"\n\nOCR JSON（{len(ocr_lines)} 行，t 仅供参考）：\n{ocr_json}\n"
    )
    return (
        f"{fewshot_block}"
        f"当前为第 {page_1based}/{total_pages} 页。\n"
        "角色：资深机械工程图纸专家。\n\n"
        f"{panel_desc}\n"
        f"{ocr_block}"
        "【职责边界】\n"
        f"{duty}"
        f"  - 上游打标认定本裁片仅含：**{tag_hint}**。请 **只输出这些字段**；不要编造未打标的块。\n\n"
        "【完整性】\n"
        f"{complete}"
        "  - revisions **无实质变更内容**：**禁止**只交空数组 []；"
        "须单条 _header_only + 与图一致的 _headers；禁止全 null 假数据行。\n\n"
        "任务：输出：\n\n"
        + "\n\n".join(sections)
        + f"\n\n其它：label/value/表头与{image_lang_ref}语言一致，禁止翻译；仅 JSON，无 Markdown。"
        + ocr_tail
        + "\n\n输出示例：\n"
        "{" + ",".join(example_parts) + "}"
    )


def _note_layout_gap_rule(*, text_ref: str) -> str:
    """技术要求 text：按图上字宽保留行内长空隙（供后续「空一字/长距离空」类审核）。"""
    return (
        "  - 【行内水平空隙 — 按字宽写入空格】以"
        f"{text_ref}为准目测；以本行邻近汉字宽度为「1 字宽」。\n"
        "    · 正常「数字后空一字再写正文」→ text 中只保留 **1 个**普通空格；\n"
        "    · 若两段可见文字之间空隙明显大于 1 字宽（序号↔正文、正文↔正文、符号↔文字皆同）→\n"
        "      估算约等于几个汉字宽，在 text 里插入**相同个数**的普通空格（四舍五入到整数，至少 2）；\n"
        "    · **禁止**把这种长空隙压成单个空格或直接拼死；OCR 的 t 常已去空格，勿被带偏。\n"
        "    例：图上「2.」与「部分着…」之间约 5 字宽 → "
        "\"2.     部分着工程面漆，颜色随工程\"（中间约 5 个空格）。\n"
    )


def build_note_grounded_vlm_prompt(
    page_1based: int,
    total_pages: int,
    ocr_lines: List[Dict[str, Any]],
    crop_meta: Dict[str, Any],
    *,
    use_dual_panel: bool = False,
    crop_only: bool = False,
) -> str:
    ocr_json = _ocr_lines_for_prompt(ocr_lines)
    _ = crop_meta
    roughness_rule = (
        "  - 【粗糙度小切图 — 文本全量】图上的表面粗糙度**图形符号**（√/检查号形等笔画）不要输出；"
        "旁边的汉字、字母、数字须**原样保留**（含 Ra/RA、其余、其它、数值）。\n"
        "    例：符号旁写「其余」「Ra12.5」→ 输出 \"其余Ra12.5\"；"
        "「其余」与「6.3」拆开 → 合并为 \"其余6.3\"；"
        "禁止丢掉图上已印出的 Ra/数字，也不要输出 √ 等符号字符。\n"
    )
    if crop_only:
        panel_desc = _CROP_ONLY_PANEL_DESC
        text_ref = "原图"
        return (
            f"当前为第 {page_1based}/{total_pages} 页。\n"
            "角色：工程图纸审核员。\n\n"
            f"{panel_desc}\n"
            "版面检测已判定本 note 裁片为 **技术要求区域**（含「技术要求」「备注」等）；无需再打标。\n\n"
            "【职责边界】\n"
            "  - 输出 **technical_requirements** 数组：每条 {{text}}（不要 ocr_line_indices / 坐标）。\n"
            f"  - text 以{text_ref}为准；**输出裁片内全部条文**，尽量不遗漏。\n"
            "  - 标题行（技术要求/备注）可单独一条或并入首条。\n"
            + _note_layout_gap_rule(text_ref=text_ref)
            + roughness_rule
            + "\n仅 JSON，无 Markdown。示例：\n"
            '{"technical_requirements":[{"text":"1. 未注倒角C1.0。"},'
            '{"text":"2.     部分着工程面漆，颜色随工程"}]}'
        )
    panel_desc = _DUAL_PANEL_DESC if use_dual_panel else _CROP_PANEL_DESC
    text_ref = "左栏原图" if use_dual_panel else "原图"
    return (
        f"当前为第 {page_1based}/{total_pages} 页。\n"
        "角色：工程图纸审核员。\n\n"
        f"{panel_desc}\n"
        "版面检测已判定本 note 裁片为 **技术要求区域**（含「技术要求」「备注」等）；无需再打标。\n"
        "附加 OCR JSON：i=行号, t=文本（**仅供参考，输出时可纠正**）, b=裁片像素框。\n\n"
        "【职责边界】\n"
        "  - 输出 **technical_requirements** 数组：每条 {{text, ocr_line_indices}}。\n"
        f"  - text 以{text_ref}为准，**可纠正 OCR 错误**；ocr_line_indices 仅用于定位。\n"
        "  - 禁止输出 box/坐标；**输出裁片内全部条文**，尽量不遗漏。\n"
        "  - 标题行（技术要求/备注）可单独一条或并入首条。\n"
        + _note_layout_gap_rule(text_ref=text_ref)
        + roughness_rule
        + f"\nOCR JSON（{len(ocr_lines)} 行，t 仅供参考）：\n{ocr_json}\n\n"
        "示例：\n"
        '{"technical_requirements":[{"text":"1. 未注倒角C1.0。","ocr_line_indices":[3]},'
        '{"text":"2.     部分着工程面漆，颜色随工程","ocr_line_indices":[4,5]}]}'
    )


def filter_vlm_result_by_tags(result: Dict[str, Any], tags: List[str], *, region: str) -> Dict[str, Any]:
    """抽取结果只保留打标允许的字段，避免未打标块被误并入整合。"""
    out: Dict[str, Any] = {}
    if region == "note":
        if "technical_requirements" in result:
            out["technical_requirements"] = result.get("technical_requirements")
        return out
    allowed = set(coarse_tags_for_result(tags))
    for key in TABLE_CONTENT_TAGS:
        if key in allowed and key in result:
            out[key] = result.get(key)
    return out


_EMPTY_CELL_TOKENS = frozenset({"", "-", "—", "－", "n/a", "na", "null", "none", "/", "无"})
_ROW_META_KEYS = frozenset(
    {
        "ocr_line_indices",
        "box_page_norm",
        "box_page",
        "box_crop",
        "box",
        "is_inferred",
        "_source_crop",
        "_header_only",
        "_header_remapped",
        "_synthetic_missing",
        "_headers",
    }
)

# 明细表常见表头词（用于识别合法列名 vs 把单元格值误当 key）
_BOM_HEADER_HINTS = (
    "序号",
    "图号",
    "标准号",
    "名称",
    "材料",
    "数量",
    "重量",
    "质量",
    "备注",
    "单件",
    "总计",
    "总重",
    "比例",
    "装配",
    "代号",
    "规格",
    "牌号",
    "件数",
    "分区",
    "标记",
)


def _bom_business_keys(row: Dict[str, Any]) -> List[str]:
    return [
        str(k)
        for k in row.keys()
        if str(k) not in _ROW_META_KEYS and not str(k).startswith("_")
    ]


def _keys_look_like_bom_headers(keys: Sequence[str]) -> bool:
    if not keys:
        return False
    hits = 0
    for k in keys:
        ks = str(k).strip()
        if any(h in ks for h in _BOM_HEADER_HINTS):
            hits += 1
    return hits >= max(1, (len(keys) + 1) // 2)


def _keys_look_like_bom_data_values(keys: Sequence[str]) -> bool:
    """列名像零件号/尺寸/小数等数据，而非表头。"""
    if not keys:
        return False
    suspicious = 0
    for k in keys:
        ks = str(k).strip()
        if not ks:
            continue
        if any(h in ks for h in _BOM_HEADER_HINTS):
            continue
        # 7-21 / GF076-2-3 / 0.44 / 纯数字 / 较长描述
        if re.fullmatch(r"\d+([.\-_/]\d+)+", ks) or re.fullmatch(r"\d+(\.\d+)?", ks):
            suspicious += 1
        elif len(ks) >= 6 and not any(h in ks for h in _BOM_HEADER_HINTS):
            suspicious += 1
    return suspicious >= max(1, (len(keys) + 1) // 2)


def collect_canonical_bom_headers(
    bom_rows: Sequence[Any],
    *,
    sources: Optional[Sequence[Dict[str, Any]]] = None,
) -> List[str]:
    """表头仅从「明细栏」裁片收集；``bom_body_only`` 续表不参与定表头。"""
    body_only_crops: set = set()
    header_source_crops: set = set()
    for src in sources or []:
        if not isinstance(src, dict):
            continue
        tags = list(src.get("tags") or [])
        cid = src.get("crop_id")
        if not cid:
            continue
        if (
            TAG_BOM_BODY_ONLY in tags
            and TAG_BOM not in tags
            and TAG_BOM_HEADER_ONLY not in tags
        ):
            body_only_crops.add(cid)
        if TAG_BOM in tags or TAG_BOM_HEADER_ONLY in tags:
            header_source_crops.add(cid)

    candidates: List[List[str]] = []
    for row in bom_rows or []:
        if not isinstance(row, dict):
            continue
        crop = row.get("_source_crop")
        if crop in body_only_crops:
            continue
        # 有 sources 时：只认主列/仅表头裁片上的行
        if header_source_crops and crop not in header_source_crops:
            continue
        keys = _bom_business_keys(row)
        if keys and _keys_look_like_bom_headers(keys):
            candidates.append(keys)
    if not candidates:
        # 回退：任意非续表、合法表头行（兼容缺 tags 的旧产物）
        for row in bom_rows or []:
            if not isinstance(row, dict):
                continue
            if row.get("_source_crop") in body_only_crops:
                continue
            keys = _bom_business_keys(row)
            if keys and _keys_look_like_bom_headers(keys):
                candidates.append(keys)
    if not candidates:
        return []
    return list(max(candidates, key=len))


def remap_bom_row_to_headers(row: Dict[str, Any], headers: Sequence[str]) -> Dict[str, Any]:
    """把非主列表头的行按列序对齐到主列表头。

    - 列名已是主表头子集 → 按主表头补齐缺失列
    - 否则（数据当 key、续表另造「图号/单重」等）→ 按出现顺序对齐到主表头
    """
    headers = [str(h) for h in headers if str(h).strip()]
    if not headers or not isinstance(row, dict):
        return row
    keys = _bom_business_keys(row)
    if not keys:
        return row
    if keys == list(headers):
        return row
    # 已是合法子集：补齐缺失列（不引入新列名）
    if set(keys) <= set(headers):
        out = {h: row.get(h) for h in headers}
        for mk, mv in row.items():
            if str(mk) in _ROW_META_KEYS or str(mk).startswith("_"):
                out[str(mk)] = mv
        return out
    # 列名与主表头不一致（含部分同名+另造列）→ 一律按列序重映射
    values = [row.get(k) for k in keys]
    out = {}
    for i, h in enumerate(headers):
        out[h] = values[i] if i < len(values) else None
    for mk, mv in row.items():
        if str(mk) in _ROW_META_KEYS or str(mk).startswith("_"):
            out[str(mk)] = mv
    out["_header_remapped"] = True
    return out



def align_merged_bom_headers(merged: Dict[str, Any]) -> None:
    """合并后：表头仅由明细栏敲定；续表（bom_body_only）不得贡献或保留新列名。"""
    bom = merged.get("bom")
    if not isinstance(bom, list) or not bom:
        return
    sources = merged.get("sources") if isinstance(merged.get("sources"), list) else []
    headers = collect_canonical_bom_headers(bom, sources=sources)
    if not headers:
        return

    body_only_crops: set = set()
    header_crops: set = set()
    for src in sources:
        if not isinstance(src, dict):
            continue
        tags = list(src.get("tags") or [])
        cid = src.get("crop_id")
        if not cid:
            continue
        if (
            TAG_BOM_BODY_ONLY in tags
            and TAG_BOM not in tags
            and TAG_BOM_HEADER_ONLY not in tags
        ):
            body_only_crops.add(cid)
        if TAG_BOM in tags or TAG_BOM_HEADER_ONLY in tags:
            header_crops.add(cid)

    fixed: List[Any] = []
    for row in bom:
        if not isinstance(row, dict):
            fixed.append(row)
            continue
        crop = row.get("_source_crop")
        keys = _bom_business_keys(row)
        # 续表：必须对齐主表头；其它裁片若冒出主表头以外的列名也对齐（防漏标 body_only）
        need = False
        if crop in body_only_crops:
            need = keys != list(headers)
        elif headers and keys and not set(keys).issubset(set(headers)):
            need = True
        elif _keys_look_like_bom_data_values(keys):
            need = True
        fixed.append(remap_bom_row_to_headers(row, headers) if need else row)
    merged["bom"] = fixed
    if headers:
        merged["_bom_canonical_headers"] = list(headers)


def _cell_value_empty(val: Any) -> bool:
    if val is None:
        return True
    if isinstance(val, str):
        return val.strip().lower() in _EMPTY_CELL_TOKENS
    return False


def table_row_is_blank(row: Any) -> bool:
    """业务单元格全部为空（忽略坐标/索引等元数据）时视为空白行。"""
    if not isinstance(row, dict):
        return True
    cells = [v for k, v in row.items() if str(k) not in _ROW_META_KEYS]
    if not cells:
        return True
    return all(_cell_value_empty(v) for v in cells)


def _revision_business_keys(row: Dict[str, Any]) -> List[str]:
    return [str(k) for k in row.keys() if str(k) not in _ROW_META_KEYS and not str(k).startswith("_")]


def _as_revision_header_only_row(row: Dict[str, Any]) -> Dict[str, Any]:
    """仅表头占位：记录列名，不造全 null 的「假内容行」。

    语义：变更栏区域存在，但无变更记录。item 审核应跳过；展示不出现全「-」行。
    """
    headers = list(_revision_business_keys(row))
    if not headers and isinstance(row.get("_headers"), list):
        headers = [str(x) for x in row["_headers"] if str(x).strip()]
    out: Dict[str, Any] = {"_header_only": True, "_headers": headers}
    indices = row.get("ocr_line_indices")
    if isinstance(indices, list) and indices:
        out["ocr_line_indices"] = indices
    return out


# 变更栏常见列表头（同裁片抽标题栏时易被误写入 title_block）
_REVISION_HEADER_LABELS = frozenset(
    {
        "标记",
        "处数",
        "分区",
        "更改文件号",
        "更改文件",
        "更改文件名",
        "签字",
        "签名",
        "（签名）",
        "年月日",
        "（年月日）",
        "年、月、日",
        "修改标记",
    }
)
# 注意：不把「日期」列入 — 标题栏签名区也有空日期行，剥离会误伤 title_block


# 明细多层「重量」：仅当 VLM 只吐了**不完整子列名**时补全。
# 禁止把已是完整叶子的「总重/单重」改写成「总计重量/单件重量」（会与图面/真值口径冲突）。
_BOM_NESTED_WEIGHT_KEY_MAP = {
    "单件": "单件重量",
    "总计": "总计重量",
}


def normalize_bom_nested_weight_keys(bom_rows: Any) -> None:
    """不完整子表头「单件」「总计」→「单件重量」「总计重量」（就地改写）。

    不改写「单重」「总重」「单重重量」「总重重量」等已是完整/已拼接的 key。
    """
    if not isinstance(bom_rows, list):
        return
    for row in bom_rows:
        if not isinstance(row, dict):
            continue
        if row.get("_header_only") and isinstance(row.get("_headers"), list):
            headers = []
            for h in row["_headers"]:
                hs = str(h or "").strip()
                headers.append(_BOM_NESTED_WEIGHT_KEY_MAP.get(hs, hs))
            row["_headers"] = headers
            continue
        keys = _bom_business_keys(row)
        for short, full in _BOM_NESTED_WEIGHT_KEY_MAP.items():
            if short in keys and full not in row:
                row[full] = row.pop(short)


def _ocr_suggests_weight_parent_band(ocr_lines: Optional[Sequence[Any]]) -> bool:
    """OCR 是否像「单重|总重」下另有共用父格「重/重量」。

    判定（任一即可）：
    - 出现粘连串「单重总重」（叠格表头 OCR 高频）；或
    - 有子列「单重/总重」且另有独立行「重」；或
    - 有粘连/子列且另有独立行「重量」（需谨慎，标题栏也可能有「重量」——
      仅当同时存在「单重总重」粘连时采信「重量」）。
    """
    if not ocr_lines:
        return False
    texts: List[str] = []
    for line in ocr_lines:
        if isinstance(line, dict):
            t = line.get("text") or line.get("transcription") or line.get("label") or ""
        else:
            t = line
        s = re.sub(r"\s+", "", str(t or ""))
        if s:
            texts.append(s)
    if not texts:
        return False
    has_glued = any(t == "单重总重" or t.startswith("单重总重") for t in texts)
    has_dan = any(t == "单重" or t.startswith("单重") for t in texts)
    has_zong = any(t == "总重" or t.startswith("总重") for t in texts)
    has_dan_zong = has_glued or (has_dan and has_zong)
    if not has_dan_zong:
        return False
    # 粘连「单重总重」本身已强烈暗示叠格，直接采信
    if has_glued:
        return True
    if any(t == "重" for t in texts):
        return True
    return False


def shrink_bom_dan_zong_zhong_without_ocr(
    bom_rows: Any,
    ocr_lines: Optional[Sequence[Any]] = None,
) -> None:
    """无叠格 OCR 证据时，把 VLM 臆造的「单重重量/总重重量」收回为「单重/总重」。

    用于真单行表头图纸（如部分 DJCB500），避免 Prompt 过度偏好叠格拼法。
    """
    if not isinstance(bom_rows, list):
        return
    if _ocr_suggests_weight_parent_band(ocr_lines):
        return
    rename = {"单重重量": "单重", "总重重量": "总重"}

    def _rename_row(row: Dict[str, Any]) -> None:
        if row.get("_header_only") and isinstance(row.get("_headers"), list):
            row["_headers"] = [rename.get(str(h or "").strip(), h) for h in row["_headers"]]
            return
        keys = _bom_business_keys(row)
        for full, short in rename.items():
            if full in keys and short not in row:
                row[short] = row.pop(full)

    for row in bom_rows:
        if isinstance(row, dict):
            _rename_row(row)


def expand_bom_dan_zong_zhong_from_ocr(
    bom_rows: Any,
    ocr_lines: Optional[Sequence[Any]] = None,
) -> None:
    """若 OCR 显示有共用「重/重量」父格，而 VLM 只吐了「单重」「总重」，补成「单重重量」「总重重量」。

    不碰已是「单重重量/单件重量」等完整 key；无 OCR 证据时不改写（保留真单行「单重/总重」图纸）。
    """
    if not isinstance(bom_rows, list) or not _ocr_suggests_weight_parent_band(ocr_lines):
        return
    rename = {"单重": "单重重量", "总重": "总重重量"}

    def _rename_row(row: Dict[str, Any]) -> None:
        if row.get("_header_only") and isinstance(row.get("_headers"), list):
            row["_headers"] = [rename.get(str(h or "").strip(), h) for h in row["_headers"]]
            return
        keys = _bom_business_keys(row)
        for short, full in rename.items():
            if short in keys and full not in row:
                row[full] = row.pop(short)

    for row in bom_rows:
        if isinstance(row, dict):
            _rename_row(row)


def _bom_key_is_weight_col(name: str) -> bool:
    s = re.sub(r"\s+", "", str(name or ""))
    if not s:
        return False
    if "备" in s:
        return False
    return ("重" in s) and (("单" in s) or ("总" in s) or s in ("重量", "质量"))


def _bom_key_is_remark_col(name: str) -> bool:
    s = re.sub(r"\s+", "", str(name or ""))
    return s in ("备注", "附注", "说明") or (s.startswith("备") and "重" not in s)


def reorder_bom_remark_after_weight(bom_rows: Any) -> None:
    """若「备注」出现在任一单/总重量列之前，挪到所有重量列之后（通常最右）。

    缓解叠格/竖排「总重」被读飘后与备注换位，导致按列序正文整列错位。
    """
    if not isinstance(bom_rows, list):
        return
    for row in bom_rows:
        if not isinstance(row, dict) or row.get("_header_only"):
            continue
        keys = _bom_business_keys(row)
        if not keys:
            continue
        remark_keys = [k for k in keys if _bom_key_is_remark_col(k)]
        weight_keys = [k for k in keys if _bom_key_is_weight_col(k)]
        if not remark_keys or not weight_keys:
            continue
        first_remark = min(keys.index(k) for k in remark_keys)
        last_weight = max(keys.index(k) for k in weight_keys)
        if first_remark > last_weight:
            continue
        rest = [k for k in keys if k not in remark_keys]
        new_order = rest + remark_keys
        if new_order == keys:
            continue
        meta = {k: v for k, v in row.items() if k not in keys}
        rebuilt = dict(meta)
        for k in new_order:
            rebuilt[k] = row.get(k)
        row.clear()
        row.update(rebuilt)


def _title_label_norm(label: Any) -> str:
    return str(label or "").strip().replace("　", " ")


def _collapse_cjk_spacing(v: Any) -> Any:
    """纯中文内容去掉字间空格/全角空格（「批 准」→「批准」）；非纯中文原样。"""
    if v is None:
        return None
    if not isinstance(v, str):
        return v
    s = v.replace("\u3000", " ").strip()
    if not s:
        return s
    compact = re.sub(r"\s+", "", s)
    if compact and re.fullmatch(r"[\u4e00-\u9fff]+", compact):
        return compact
    return s


def _collapse_title_row_cjk_spacing(row: Dict[str, Any]) -> None:
    if "label" in row:
        row["label"] = _collapse_cjk_spacing(row.get("label"))
    if "value" in row:
        row["value"] = _collapse_cjk_spacing(row.get("value"))


def normalize_title_sheet_page_fields(rows: Any) -> List[Any]:
    """把拆碎的「第/共/张/页」合并为「第张」「共张」（或图上为页时「第页」「共页」）。

    正式链路在 sanitize 中调用，压多检碎条。
    """
    if not isinstance(rows, list):
        return rows if isinstance(rows, list) else []

    di_val: Any = None
    gong_val: Any = None
    di_ocr: List[int] = []
    gong_ocr: List[int] = []
    di_unit = "张"  # 张 or 页
    gong_unit = "张"
    saw_di = False
    saw_gong = False
    kept: List[Any] = []

    def _extend_ocr(bucket: List[int], indices: Any) -> None:
        if not isinstance(indices, list):
            return
        for x in indices:
            try:
                i = int(x)
            except (TypeError, ValueError):
                continue
            if i not in bucket:
                bucket.append(i)

    for row in rows:
        if not isinstance(row, dict):
            kept.append(row)
            continue
        label = _title_label_norm(row.get("label"))
        value = row.get("value")
        indices = row.get("ocr_line_indices")
        compact = re.sub(r"\s+", "", label)

        if compact in ("第张", "第页") or re.fullmatch(r"第\s*[张页]", label):
            saw_di = True
            di_unit = "页" if "页" in compact or "页" in label else "张"
            if not _cell_value_empty(value):
                di_val = value
            _extend_ocr(di_ocr, indices)
            continue
        if compact in ("共张", "共页") or re.fullmatch(r"共\s*[张页]", label):
            saw_gong = True
            gong_unit = "页" if "页" in compact or "页" in label else "张"
            if not _cell_value_empty(value):
                gong_val = value
            _extend_ocr(gong_ocr, indices)
            continue
        if label == "第":
            saw_di = True
            if not _cell_value_empty(value):
                di_val = value
            _extend_ocr(di_ocr, indices)
            continue
        if label == "共":
            saw_gong = True
            if not _cell_value_empty(value):
                gong_val = value
            _extend_ocr(gong_ocr, indices)
            continue
        if label in ("张", "页"):
            unit = "页" if label == "页" else "张"
            if saw_gong and not saw_di:
                gong_unit = unit
                _extend_ocr(gong_ocr, indices)
            elif saw_di:
                di_unit = unit
                _extend_ocr(di_ocr, indices)
            elif saw_gong:
                gong_unit = unit
                _extend_ocr(gong_ocr, indices)
            continue

        kept.append(row)

    def _sheet_row(lab: str, val: Any, ocr: List[int]) -> Dict[str, Any]:
        item: Dict[str, Any] = {
            "label": lab,
            "value": None if _cell_value_empty(val) else val,
        }
        if ocr:
            item["ocr_line_indices"] = list(ocr)
        return item

    if saw_di or not _cell_value_empty(di_val):
        kept.append(_sheet_row(f"第{di_unit}", di_val, di_ocr))
    if saw_gong or not _cell_value_empty(gong_val):
        kept.append(_sheet_row(f"共{gong_unit}", gong_val, gong_ocr))
    return kept


_BOM_HEADER_POLLUTION_LABELS = frozenset(
    {
        "序号",
        "代号",
        "名称",
        "数量",
        "材料",
        "单件重量",
        "总计重量",
        "备注",
        "单件",
        "总计",
        "总重",
        "图号或标准号",
        "标准号",
    }
)


def strip_bom_headers_from_title_block(result: Dict[str, Any]) -> None:
    """同裁片若误把明细列表头写入 title_block（多为空 value），且出现 ≥3 个典型列名则剥离。"""
    tb = result.get("title_block")
    if not isinstance(tb, list) or not tb:
        return
    hit = 0
    for row in tb:
        if not isinstance(row, dict):
            continue
        lab = _collapse_cjk_spacing(_title_label_norm(row.get("label")))
        if lab in _BOM_HEADER_POLLUTION_LABELS and _cell_value_empty(row.get("value")):
            hit += 1
    if hit < 3:
        return
    cleaned: List[Any] = []
    for row in tb:
        if not isinstance(row, dict):
            cleaned.append(row)
            continue
        lab = _collapse_cjk_spacing(_title_label_norm(row.get("label")))
        if lab in _BOM_HEADER_POLLUTION_LABELS and _cell_value_empty(row.get("value")):
            continue
        cleaned.append(row)
    result["title_block"] = cleaned


def strip_revision_headers_from_title_block(result: Dict[str, Any]) -> None:
    """去掉误写入 title_block 的变更列表头（多为空 value；含「（签名）」「（年月日）」）。

    不剥离「日期」：标题栏签名区常见空日期行。
    """
    tb = result.get("title_block")
    if not isinstance(tb, list) or not tb:
        return
    rev_keys = set()
    for row in result.get("revisions") or []:
        if isinstance(row, dict):
            rev_keys.update(_revision_business_keys(row))
            headers = row.get("_headers")
            if isinstance(headers, list):
                rev_keys.update(str(h).strip() for h in headers if str(h).strip())
    ban = set(_REVISION_HEADER_LABELS) | {
        k for k in rev_keys if k and k != "日期"
    }

    cleaned: List[Any] = []
    for row in tb:
        if not isinstance(row, dict):
            cleaned.append(row)
            continue
        label = _collapse_cjk_spacing(_title_label_norm(row.get("label")))
        if label in ban and _cell_value_empty(row.get("value")):
            continue
        cleaned.append(row)
    result["title_block"] = cleaned


def _strip_roughness_symbol_chars(text: str) -> str:
    """只去掉粗糙度图形符号笔画；保留 Ra/数字/汉字等文本。"""
    t = str(text or "")
    for ch in ("√", "✓", "✔", "△", "▲", "▽", "▼", "⌀"):
        t = t.replace(ch, "")
    return t.strip()


def _merge_roughness_tech_items(items: List[Any]) -> List[Any]:
    """合并「其余/其它」+ 数值/Ra 拆行；去掉粗糙度图形符号，保留 Ra 等文本。"""
    if not items:
        return items
    normalized: List[Dict[str, Any]] = []
    for it in items:
        if isinstance(it, str):
            row: Dict[str, Any] = {"text": it}
        elif isinstance(it, dict):
            row = dict(it)
        else:
            continue
        raw = _strip_roughness_symbol_chars(str(row.get("text") or ""))
        row["text"] = raw
        if not raw:
            continue
        normalized.append(row)

    def _merge_ids(a: Dict[str, Any], b: Dict[str, Any]) -> List[int]:
        ids: List[int] = []
        for src in (a, b):
            raw_ids = src.get("ocr_line_indices")
            if isinstance(raw_ids, list):
                for x in raw_ids:
                    try:
                        ii = int(x)
                    except (TypeError, ValueError):
                        continue
                    if ii not in ids:
                        ids.append(ii)
        return ids

    out: List[Dict[str, Any]] = []
    i = 0
    lead_pat = re.compile(r"^(其余|其它|其他)$")
    num_pat = re.compile(r"^(?:[Rr][Aa])?\d+(?:\.\d+)?$")
    spaced_pat = re.compile(r"^(其余|其它|其他)\s*((?:[Rr][Aa])?\d+(?:\.\d+)?)$")
    while i < len(normalized):
        cur = normalized[i]
        text_cur = str(cur.get("text") or "").strip()
        compact = re.sub(r"\s+", "", text_cur)
        nxt = normalized[i + 1] if i + 1 < len(normalized) else None
        nxt_text = str((nxt or {}).get("text") or "").strip() if nxt else ""
        nxt_compact = re.sub(r"\s+", "", nxt_text) if nxt else ""
        # 「其余」/「其它」后紧跟 Ra12.5 或纯数值 → 合并（保留 Ra）
        if nxt and lead_pat.fullmatch(compact) and num_pat.fullmatch(nxt_compact):
            merged = dict(cur)
            merged["text"] = f"{compact}{nxt_compact}"
            ids = _merge_ids(cur, nxt)
            if ids:
                merged["ocr_line_indices"] = ids
            out.append(merged)
            i += 2
            continue
        # 「其余 6.3」/「其余 Ra12.5」 internally spaced → 折叠空白，保留 Ra
        m = spaced_pat.fullmatch(text_cur)
        if m:
            cur = dict(cur)
            cur["text"] = f"{m.group(1)}{m.group(2)}"
        out.append(cur)
        i += 1
    return out



def sanitize_vlm_result_rows(
    result: Dict[str, Any],
    *,
    ocr_lines: Optional[Sequence[Any]] = None,
) -> Dict[str, Any]:
    """抽取后轻量清洗：

    - revisions：只保留有内容的数据行；仅表头时保留一条 ``_header_only`` 标记（无假空值列）
    - bom：多层重量子列 key 规范化；OCR 证据下「单重/总重」→「单重重量/总重重量」
    - title_block：去掉误入的变更列表头（不再强制合并「第/共 张」）
    - technical_requirements：粗糙度图形符号剥离、保留 Ra 文本、「其余/其它」+数值合并
    """
    out = result if isinstance(result, dict) else {}
    rev = out.get("revisions")
    if isinstance(rev, list):
        header_rows = [
            r for r in rev if isinstance(r, dict) and bool(r.get("_header_only"))
        ]
        data_rows = [
            r
            for r in rev
            if isinstance(r, dict)
            and not r.get("_header_only")
            and not table_row_is_blank(r)
        ]
        if data_rows:
            out["revisions"] = data_rows
        elif header_rows:
            out["revisions"] = [_as_revision_header_only_row(header_rows[0])]
        else:
            blank_with_keys = [
                r
                for r in rev
                if isinstance(r, dict) and _revision_business_keys(r)
            ]
            if blank_with_keys:
                # 全空业务列 → 折叠为仅表头标记，去掉假内容行
                out["revisions"] = [_as_revision_header_only_row(blank_with_keys[0])]
            else:
                out["revisions"] = []

    bom = out.get("bom")
    if isinstance(bom, list):
        normalize_bom_nested_weight_keys(bom)
        expand_bom_dan_zong_zhong_from_ocr(bom, ocr_lines)
        shrink_bom_dan_zong_zhong_without_ocr(bom, ocr_lines)
        reorder_bom_remark_after_weight(bom)

    if isinstance(out.get("title_block"), list):
        strip_revision_headers_from_title_block(out)
        strip_bom_headers_from_title_block(out)
        for row in out.get("title_block") or []:
            if isinstance(row, dict):
                _collapse_title_row_cjk_spacing(row)
        # 页次碎条合并（第/共/张/页 → 第张/共张 等），压多检
        out["title_block"] = normalize_title_sheet_page_fields(out.get("title_block"))

    add = out.get("additional_block")
    if isinstance(add, list):
        for row in add:
            if isinstance(row, dict):
                _collapse_title_row_cjk_spacing(row)

    tech = out.get("technical_requirements")
    if isinstance(tech, list):
        out["technical_requirements"] = _merge_roughness_tech_items(tech)

    return out


def _call_vlm_json(
    vlm_demo: Any,
    *,
    b64: str,
    prompt: str,
    api_base: str,
    model_name: str,
    api_token: str,
    notify: Callable[[str], None],
    timing_label: str,
    image_uris: Optional[List[str]] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any], str]:
    uris = list(image_uris) if image_uris else [b64]
    parsed, vm, raw = vlm_demo._vision_chat_streaming_json_object(
        uris,
        prompt,
        api_base,
        model_name,
        api_token,
        status_callback=notify,
        timing_label=timing_label,
    )
    if not isinstance(parsed, dict):
        parsed = {}
    return parsed, vm if isinstance(vm, dict) else {}, str(raw or "")


def resolve_page_dirs_for_table_tag(text_coord_or_page: Path) -> List[Path]:
    """接受 page_dir（含 stage2_crops）或 text_coord 根（含 page_*）。"""
    root = Path(text_coord_or_page).expanduser().resolve()
    if not root.is_dir():
        return []
    if (root / "stage2_crops").is_dir():
        return [root]
    pages = sorted(
        p for p in root.glob("page_*") if p.is_dir() and (p / "stage2_crops").is_dir()
    )
    return pages


def load_crop_metas_from_stage2(stage2: Path) -> List[Dict[str, Any]]:
    """读取 stage2_crops/*_meta.json。"""
    if not stage2.is_dir():
        return []
    metas: List[Dict[str, Any]] = []
    for meta_f in sorted(stage2.glob("*_meta.json")):
        try:
            metas.append(json.loads(meta_f.read_text(encoding="utf-8")))
        except Exception:
            continue
    return metas


def tag_crops_with_vlm(
    *,
    crop_metas: List[Dict[str, Any]],
    stage2: Path,
    vlm_demo: Any,
    api_base: str,
    model_name: str,
    api_token: str,
    page_1based: int = 1,
    total_pages: int = 1,
    status_callback: Optional[Callable[[str], None]] = None,
    write_stage4_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """对已有 stage2 裁片跑 Stage4a 打标（可复用 few-shot）；不跑 OCR/抽取。

    返回 ``{"tags_by_crop", "tag_metrics_by_crop", "crops", "fewshot_n", "stats"}``。
    """

    def notify(msg: str) -> None:
        if status_callback:
            status_callback(msg)

    tags_by_crop: Dict[str, List[str]] = {}
    tag_metrics_by_crop: Dict[str, Dict[str, Any]] = {}
    stats: Dict[str, Any] = {
        "table_tagged": 0,
        "note": 0,
        "other_or_failed": 0,
        "by_crop_sec": {},
    }
    stage4 = write_stage4_dir
    if stage4 is not None:
        stage4.mkdir(parents=True, exist_ok=True)

    fewshot_uris: List[str] = []
    fewshot_caps: List[Dict[str, Any]] = []
    try:
        from text_extract_service.pipeline.table_tag_fewshot import (
            fewshot_enabled,
            load_table_tag_fewshot_images,
        )

        fewshot_uris, fewshot_caps = load_table_tag_fewshot_images()
        if fewshot_uris:
            notify(
                f"  table 打标 few-shot 轻量启用：{len(fewshot_uris)} 张示例"
                f"（图例总览）+ 1 张待判 enabled={fewshot_enabled()}"
            )
    except Exception as e:
        notify(f"  table 打标 few-shot 加载失败，回退无示例图: {e}")
        fewshot_uris, fewshot_caps = [], []

    crops_out: List[Dict[str, Any]] = []
    for meta in crop_metas:
        cid = str(meta.get("crop_id") or "")
        region = str(meta.get("region_type") or "")
        entry: Dict[str, Any] = {
            "crop_id": cid,
            "region_type": region,
            "crop_path": meta.get("crop_path"),
            "page_xyxy": meta.get("page_xyxy") or meta.get("source_xyxy"),
            "tags": [],
        }
        if meta.get("page_width") and meta.get("page_height"):
            entry["page_width"] = meta.get("page_width")
            entry["page_height"] = meta.get("page_height")
        if region == "note":
            tags_by_crop[cid] = [TAG_TECH]
            entry["tags"] = [TAG_TECH]
            entry["fixed"] = True
            stats["note"] += 1
            crops_out.append(entry)
            if stage4 is not None:
                _write_json(
                    stage4 / f"{cid}_tags.json",
                    {"crop_id": cid, "region_type": region, "tags": [TAG_TECH], "fixed": True},
                )
            continue
        if region != "table" or not cid:
            tags_by_crop[cid] = [TAG_OTHER] if cid else []
            entry["tags"] = [TAG_OTHER] if cid else []
            stats["other_or_failed"] += 1
            crops_out.append(entry)
            continue

        crop_rel = meta.get("crop_path") or f"{cid}.png"
        crop_path = stage2 / str(crop_rel)
        crop_t0 = time.perf_counter()
        try:
            crop_img = Image.open(crop_path).convert("RGB")
            b64_tag = _pil_to_base64_uri(crop_img)
            tag_prompt = build_table_tag_vlm_prompt(
                page_1based,
                total_pages,
                None,
                meta,
                fewshot_captions=fewshot_caps,
            )
            tag_images = list(fewshot_uris) + [b64_tag] if fewshot_uris else [b64_tag]
            tag_parsed, tag_vm, tag_raw = _call_vlm_json(
                vlm_demo,
                b64=b64_tag,
                prompt=tag_prompt,
                api_base=api_base,
                model_name=model_name,
                api_token=api_token,
                notify=notify,
                timing_label=f"vlm_{cid}_tag",
                image_uris=tag_images,
            )
            tags = normalize_table_tags(tag_parsed)
            tags_by_crop[cid] = tags
            tag_metrics_by_crop[cid] = tag_vm if isinstance(tag_vm, dict) else {}
            entry["tags"] = tags
            entry["raw"] = tag_parsed
            stats["table_tagged"] += 1
            if stage4 is not None:
                _write_json(
                    stage4 / f"{cid}_tags.json",
                    {
                        "crop_id": cid,
                        "region_type": region,
                        "tags": tags,
                        "raw": tag_parsed,
                        "metrics": tag_vm,
                        "tag_before_ocr": True,
                        "fewshot_n": len(fewshot_uris),
                    },
                )
                _write_text(stage4 / f"{cid}_tag_raw.txt", tag_raw)
            crop_sec = round(time.perf_counter() - crop_t0, 3)
            stats["by_crop_sec"][cid] = crop_sec
            notify(f"  {cid} 打标 → {tags}（{crop_sec:.3f}s）")
        except Exception as e:
            tags_by_crop[cid] = [TAG_OTHER]
            entry["tags"] = [TAG_OTHER]
            entry["error"] = str(e)
            stats["other_or_failed"] += 1
            crop_sec = round(time.perf_counter() - crop_t0, 3)
            stats["by_crop_sec"][cid] = crop_sec
            notify(f"  {cid} 打标失败，降级 other（{crop_sec:.3f}s）: {e}")
            if stage4 is not None:
                _write_json(
                    stage4 / f"{cid}_tags.json",
                    {
                        "crop_id": cid,
                        "region_type": region,
                        "tags": [TAG_OTHER],
                        "error": str(e),
                        "tag_before_ocr": True,
                    },
                )
        crops_out.append(entry)

    # —— 后处理校验（可配置）：自动纠偏 + 可选 VLM 复判 ——
    post_stats: Dict[str, Any] = {"enabled": False}
    try:
        from text_extract_service.pipeline.table_tag_postprocess import (
            load_tag_postprocess_config,
            run_tag_postprocess_pass,
        )

        pp_cfg = load_tag_postprocess_config()
        if pp_cfg.enabled:
            meta_by_id = {
                str(m.get("crop_id") or ""): m
                for m in crop_metas
                if str(m.get("crop_id") or "")
            }
            # 打标旁路通常无 stage3：为 OCR 规则（补 bom / 纠偏 body）按需 OCR
            ocr_by: Dict[str, Any] = {}
            need_ocr = bool(
                pp_cfg.rules.get("title_add_bom_ocr")
                or pp_cfg.rules.get("bom_vs_body_ocr")
            )
            if need_ocr:
                try:
                    ocr_engine = create_paddleocr_engine()
                    for cid, tags in tags_by_crop.items():
                        meta = meta_by_id.get(cid) or {}
                        if str(meta.get("region_type") or "") != "table":
                            continue
                        # 有 title 或 bom 的裁片才 OCR，控制成本
                        if TAG_TITLE not in tags and TAG_BOM not in tags:
                            continue
                        crop_rel = meta.get("crop_path") or f"{cid}.png"
                        crop_path = stage2 / str(crop_rel)
                        if not crop_path.is_file():
                            continue
                        payload = run_ocr_on_crop(
                            ocr_engine, crop_path, meta, OCR_MIN_SCORE
                        )
                        ocr_by[cid] = payload.get("lines") or []
                        notify(
                            f"  后处理 OCR {cid}: {len(ocr_by[cid])} 行"
                        )
                except Exception as e:
                    notify(f"  后处理按需 OCR 跳过: {e}")

            def _rejudge(cid: str, reasons: List[str]) -> List[str]:
                meta = meta_by_id.get(cid) or {}
                crop_rel = meta.get("crop_path") or f"{cid}.png"
                crop_path = stage2 / str(crop_rel)
                crop_img = Image.open(crop_path).convert("RGB")
                b64_tag = _pil_to_base64_uri(crop_img)
                tag_prompt = build_table_tag_vlm_prompt(
                    page_1based,
                    total_pages,
                    None,
                    meta,
                    fewshot_captions=fewshot_caps,
                    rejudge_hints=reasons or None,
                )
                tag_images = list(fewshot_uris) + [b64_tag] if fewshot_uris else [b64_tag]
                tag_parsed, tag_vm, tag_raw = _call_vlm_json(
                    vlm_demo,
                    b64=b64_tag,
                    prompt=tag_prompt,
                    api_base=api_base,
                    model_name=model_name,
                    api_token=api_token,
                    notify=notify,
                    timing_label=f"vlm_{cid}_tag_rejudge",
                    image_uris=tag_images,
                )
                new_tags = normalize_table_tags(tag_parsed)
                tag_metrics_by_crop[cid] = tag_vm if isinstance(tag_vm, dict) else {}
                if stage4 is not None:
                    _write_json(
                        stage4 / f"{cid}_tags_rejudge.json",
                        {
                            "crop_id": cid,
                            "tags": new_tags,
                            "raw": tag_parsed,
                            "metrics": tag_vm,
                            "rejudge_reasons": reasons,
                            "fewshot_n": len(fewshot_uris),
                        },
                    )
                    _write_text(stage4 / f"{cid}_tag_rejudge_raw.txt", tag_raw)
                return new_tags

            post_stats = run_tag_postprocess_pass(
                crop_metas=crop_metas,
                tags_by_crop=tags_by_crop,
                cfg=pp_cfg,
                ocr_by_crop=ocr_by or None,
                rejudge_fn=_rejudge if pp_cfg.rejudge else None,
                notify=notify,
            )
            # 同步 crops_out 展示字段
            by_entry = {str(e.get("crop_id") or ""): e for e in crops_out}
            for cid, tags in tags_by_crop.items():
                if cid in by_entry:
                    by_entry[cid]["tags"] = list(tags)
                    if cid in (post_stats.get("rejudged") or {}):
                        by_entry[cid]["rejudged"] = True
                    if cid in (post_stats.get("auto_fixed") or {}):
                        by_entry[cid]["auto_fixed"] = True
                if stage4 is not None and (
                    cid in (post_stats.get("rejudged") or {})
                    or cid in (post_stats.get("auto_fixed") or {})
                ):
                    _write_json(
                        stage4 / f"{cid}_tags.json",
                        {
                            "crop_id": cid,
                            "region_type": "table",
                            "tags": list(tags),
                            "postprocess": True,
                            "rejudged": cid in (post_stats.get("rejudged") or {}),
                            "auto_fixed": cid in (post_stats.get("auto_fixed") or {}),
                        },
                    )
    except Exception as e:
        notify(f"  table 打标后处理跳过: {e}")
        post_stats = {"enabled": False, "error": str(e)}

    return {
        "tags_by_crop": tags_by_crop,
        "tag_metrics_by_crop": tag_metrics_by_crop,
        "crops": crops_out,
        "fewshot_n": len(fewshot_uris),
        "stats": stats,
        "postprocess": post_stats,
    }



def _stage4b_fewshot_for_tags(tags: Sequence[str]) -> Tuple[List[str], List[Dict[str, Any]]]:
    """Stage4b 区域提示图；失败或未启用时返回空。"""
    try:
        from text_extract_service.pipeline.structure_extract_fewshot import (
            load_structure_extract_fewshot_for_tags,
            structure_extract_fewshot_enabled,
        )

        if not structure_extract_fewshot_enabled():
            return [], []
        return load_structure_extract_fewshot_for_tags(tags)
    except Exception:
        return [], []

def extract_page_from_stage2(
    *,
    page_dir: Path,
    tags_by_crop: Dict[str, List[str]],
    ocr_engine: Any,
    vlm_demo: Any,
    api_base: str,
    model_name: str,
    api_token: str,
    page_1based: int = 1,
    total_pages: int = 1,
    status_callback: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """旁路结构化：复用已有 stage2_crops + 预设标签，只跑 OCR + Stage4b 抽取。

    不跑版面检测、不跑 Stage4a 打标。供评测台「结构化节点」消费 GT-A + GT-T。
    """
    def notify(msg: str) -> None:
        if status_callback:
            status_callback(msg)

    page_dir = Path(page_dir)
    stage2 = page_dir / "stage2_crops"
    crop_metas = load_crop_metas_from_stage2(stage2)
    if not crop_metas:
        raise FileNotFoundError(f"无 stage2 裁片: {stage2}")

    page_w = int(float(crop_metas[0].get("page_width") or 0))
    page_h = int(float(crop_metas[0].get("page_height") or 0))
    for m in crop_metas:
        if float(m.get("page_width") or 0) > page_w:
            page_w = int(float(m["page_width"]))
        if float(m.get("page_height") or 0) > page_h:
            page_h = int(float(m["page_height"]))

    # 合并预设标签；note 固定技术要求
    resolved_tags: Dict[str, List[str]] = {}
    for meta in crop_metas:
        cid = str(meta.get("crop_id") or "")
        region = str(meta.get("region_type") or "")
        if region == "note":
            resolved_tags[cid] = [TAG_TECH]
        else:
            tags = normalize_table_tags(tags_by_crop.get(cid) or meta.get("tags") or [])
            resolved_tags[cid] = tags if tags else [TAG_OTHER]

    stage3 = page_dir / "stage3_ocr"
    stage3.mkdir(parents=True, exist_ok=True)
    stage4 = page_dir / "stage4_vlm"
    stage4.mkdir(parents=True, exist_ok=True)
    ocr_payloads: Dict[str, Dict[str, Any]] = {}

    notify(f"Stage3 OCR（预设标签）crops={len(crop_metas)}")
    for meta in crop_metas:
        cid = meta["crop_id"]
        crop_path = stage2 / meta["crop_path"]
        tags = resolved_tags.get(cid) or []
        region = str(meta.get("region_type") or "")
        need = region == "note" or (
            region == "table" and table_tags_need_extract(tags)
        )
        if not need:
            stub = {
                "crop_id": cid,
                "lines": [],
                "line_count": 0,
                "skipped": True,
                "skip_reason": "tags_other_only",
                "tags": tags,
            }
            ocr_payloads[cid] = stub
            _write_json(stage3 / f"{cid}_ocr.json", stub)
            notify(f"  {cid}: 纯 other，跳过 OCR")
            continue
        ocr_payload = run_ocr_on_crop(ocr_engine, crop_path, meta, OCR_MIN_SCORE)
        ocr_payloads[cid] = ocr_payload
        _write_json(stage3 / f"{cid}_ocr.json", ocr_payload)
        vlm_opts = resolve_stage4b_vlm_options(tags, region_type=region)
        prepare_vlm_input_image(
            crop_path, ocr_payload, stage3, cid, use_dual_panel=vlm_opts["use_dual_panel"]
        )
        notify(f"  {cid}: {ocr_payload.get('line_count', 0)} 行 OCR")

    notify("Stage4b 按预设标签抽取…")
    vlm_results: List[Dict[str, Any]] = []
    canonical_bom_headers: List[str] = []

    def _extract_order_key(m: Dict[str, Any]) -> Tuple[int, str]:
        cid0 = str(m.get("crop_id") or "")
        tags0 = resolved_tags.get(cid0) or []
        body = TAG_BOM_BODY_ONLY in tags0 and TAG_BOM not in tags0
        return (1 if body else 0, cid0)

    for meta in sorted(crop_metas, key=_extract_order_key):
        cid = meta["crop_id"]
        region = str(meta.get("region_type") or "")
        crop_path = stage2 / meta["crop_path"]
        tags = list(resolved_tags.get(cid) or [])
        ocr_lines = (ocr_payloads.get(cid) or {}).get("lines") or []
        ocr_payload = ocr_payloads.get(cid) or {"lines": ocr_lines}
        entry: Dict[str, Any] = {
            "crop_id": cid,
            "region_type": region,
            "tags": tags,
            "skipped": False,
            "result": {},
            "metrics": {},
        }
        try:
            vlm_opts = resolve_stage4b_vlm_options(tags, region_type=region)
            crop_only = bool(vlm_opts["crop_only"])
            use_dual = bool(vlm_opts["use_dual_panel"])
            if region == "note":
                vlm_input_path = prepare_vlm_input_image(
                    crop_path, ocr_payload, stage3, cid, use_dual_panel=use_dual
                )
                b64 = _pil_to_base64_uri(Image.open(vlm_input_path).convert("RGB"))
                prompt = build_note_grounded_vlm_prompt(
                    page_1based,
                    total_pages,
                    ocr_lines,
                    meta,
                    use_dual_panel=use_dual,
                    crop_only=crop_only,
                )
                parsed, vm, raw = _call_vlm_json(
                    vlm_demo,
                    b64=b64,
                    prompt=prompt,
                    api_base=api_base,
                    model_name=model_name,
                    api_token=api_token,
                    notify=notify,
                    timing_label=f"vlm_{cid}_note",
                )
                filtered = filter_vlm_result_by_tags(parsed, tags, region="note")
                enriched = finalize_vlm_result(
                    filtered, ocr_lines, page_w, page_h, crop_only=crop_only
                )
                entry["result"] = enriched
                entry["structure_extract_mode"] = vlm_opts["structure_extract_mode"]
                entry["use_dual_panel"] = use_dual
                entry["vlm_image"] = vlm_opts["vlm_image"]
                entry["metrics"] = {"extract": vm}
                _write_json(stage4 / f"{cid}_result.json", enriched)
                _write_text(stage4 / f"{cid}_vlm_raw.txt", raw)
                notify(f"  {cid} note→技术要求 完成")
            elif region == "table":
                if not table_tags_need_extract(tags):
                    entry["skipped"] = True
                    _write_json(
                        stage4 / f"{cid}_result.json",
                        {
                            "skipped": True,
                            "tags": tags,
                            "reason": "tags_other_only",
                        },
                    )
                    notify(f"  {cid} 纯 other，跳过抽取")
                else:
                    vlm_input_path = prepare_vlm_input_image(
                        crop_path, ocr_payload, stage3, cid, use_dual_panel=use_dual
                    )
                    b64 = _pil_to_base64_uri(Image.open(vlm_input_path).convert("RGB"))
                    is_body = TAG_BOM_BODY_ONLY in tags and TAG_BOM not in tags
                    fs_uris, fs_caps = _stage4b_fewshot_for_tags(tags)
                    if fs_uris:
                        notify(f"  {cid} 抽取 few-shot 提示图 {len(fs_uris)} 张")
                    prompt = build_table_grounded_vlm_prompt(
                        page_1based,
                        total_pages,
                        ocr_lines,
                        meta,
                        tags=tags,
                        bom_header_hint=canonical_bom_headers if is_body else None,
                        use_dual_panel=use_dual,
                        crop_only=crop_only,
                        fewshot_captions=fs_caps,
                    )
                    extract_images = list(fs_uris) + [b64] if fs_uris else [b64]
                    parsed, vm, raw = _call_vlm_json(
                        vlm_demo,
                        b64=b64,
                        prompt=prompt,
                        api_base=api_base,
                        model_name=model_name,
                        api_token=api_token,
                        notify=notify,
                        timing_label=f"vlm_{cid}_table",
                        image_uris=extract_images,
                    )
                    filtered = filter_vlm_result_by_tags(parsed, tags, region="table")
                    enriched = finalize_vlm_result(
                        filtered, ocr_lines, page_w, page_h, crop_only=crop_only
                    )
                    entry["result"] = enriched
                    entry["structure_extract_mode"] = vlm_opts["structure_extract_mode"]
                    entry["use_dual_panel"] = use_dual
                    entry["vlm_image"] = vlm_opts["vlm_image"]
                    entry["metrics"] = {"extract": vm}
                    _write_json(stage4 / f"{cid}_result.json", enriched)
                    _write_text(stage4 / f"{cid}_vlm_raw.txt", raw)
                    if not is_body:
                        for brow in enriched.get("bom") or []:
                            if isinstance(brow, dict):
                                keys = _bom_business_keys(brow)
                                if keys and _keys_look_like_bom_headers(keys):
                                    canonical_bom_headers = keys
                                    break
                    notify(f"  {cid} 抽取 {tags} 完成")
            else:
                entry["skipped"] = True
                entry["tags"] = [TAG_OTHER]
        except Exception as e:  # noqa: BLE001
            entry["error"] = str(e)
            entry["result"] = {}
            notify(f"  {cid} 抽取失败: {e}")
        meta["tags"] = list(entry.get("tags") or tags)
        meta["ocr_skipped"] = bool((ocr_payloads.get(cid) or {}).get("skipped"))
        meta["extract_skipped"] = bool(entry.get("skipped"))
        if "structure_extract_mode" in entry:
            meta["structure_extract_mode"] = entry["structure_extract_mode"]
        if "use_dual_panel" in entry:
            meta["use_dual_panel"] = entry["use_dual_panel"]
            meta["vlm_image"] = entry.get("vlm_image")
        _write_json(stage2 / f"{cid}_meta.json", meta)
        vlm_results.append(entry)

    final_dir = page_dir / "final"
    final_dir.mkdir(parents=True, exist_ok=True)
    merged = merge_page_results(vlm_results)
    merged["page"] = page_1based
    merged["page_size"] = {"width": page_w, "height": page_h}
    merged["crop_count"] = len(crop_metas)
    # 合并后再做一次 OCR 叠格补全（避免单裁片 finalize 漏改或续列对齐后回退）
    all_ocr_lines: List[Dict[str, Any]] = []
    for _cid, payload in (ocr_payloads or {}).items():
        if isinstance(payload, dict):
            for ln in payload.get("lines") or []:
                if isinstance(ln, dict):
                    all_ocr_lines.append(ln)
    expand_bom_dan_zong_zhong_from_ocr(merged.get("bom"), all_ocr_lines)
    shrink_bom_dan_zong_zhong_without_ocr(merged.get("bom"), all_ocr_lines)
    reorder_bom_remark_after_weight(merged.get("bom"))
    recompute_merged_boxes_from_ocr_data(merged, ocr_payloads)
    expand_merged_bom_boxes_x_to_crop(merged, crop_metas)
    from text_extract_service.pipeline.title_block_gb_key_infer import (
        apply_gb_key_infer_to_merged,
    )

    apply_gb_key_infer_to_merged(merged, ocr_data_by_crop=ocr_payloads)
    _write_json(final_dir / "merged.json", merged)

    return {
        "merged": merged,
        "crop_metas": crop_metas,
        "vlm_results": vlm_results,
        "tags_by_crop": resolved_tags,
        "page_size": {"width": page_w, "height": page_h},
    }


def _box_page_norm_from_ocr_indices(
    indices: Any,
    ocr_lines: List[Dict[str, Any]],
    page_w: int,
    page_h: int,
) -> Optional[List[float]]:
    if not isinstance(indices, list):
        return None
    boxes: List[List[float]] = []
    by_idx = {int(ln["index"]): ln for ln in ocr_lines if "index" in ln}
    for idx in indices:
        try:
            ln = by_idx.get(int(idx))
        except (TypeError, ValueError):
            continue
        if not ln:
            continue
        bp_norm = ln.get("box_page_norm")
        if isinstance(bp_norm, list) and len(bp_norm) == 4:
            boxes.append([float(v) for v in bp_norm])
            continue
        bp = ln.get("box_page")
        if isinstance(bp, list) and len(bp) == 4 and page_w > 0 and page_h > 0:
            boxes.append([float(v) for v in bp])
    merged = _merge_boxes(boxes)
    if merged is None:
        return None
    if all(0 <= v <= 1000 for v in merged):
        return [round(v, 2) for v in merged]
    if page_w > 0 and page_h > 0:
        return _norm_box_page_pixel(merged, page_w, page_h)
    return None


def _apply_ocr_box_to_row(
    row: Dict[str, Any],
    ocr_lines: List[Dict[str, Any]],
    page_w: int,
    page_h: int,
) -> None:
    """有 ocr_line_indices 时一律以 OCR 为准覆盖 box_page_norm（避免 VLM 误填像素坐标）。"""
    if not isinstance(row, dict):
        return
    indices = row.get("ocr_line_indices")
    if not isinstance(indices, list) or not indices:
        return
    bb = _box_page_norm_from_ocr_indices(indices, ocr_lines, page_w, page_h)
    if bb is not None:
        row["box_page_norm"] = bb


def _bom_row_cell_pairs(row: Dict[str, Any]) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    for k in _bom_business_keys(row):
        v = row.get(k)
        if _cell_value_empty(v):
            continue
        s = str(v).strip()
        if not s:
            continue
        # 跳过与表头字面相同的「值」（避免把表头行框进来）
        if any(h == s or h in s and len(s) <= len(h) + 1 for h in _BOM_HEADER_HINTS):
            if s in _BOM_HEADER_HINTS or s in ("序号", "代号", "名称", "材料", "数量", "备注"):
                continue
        out.append((str(k), s))
    return out


def refine_bom_row_box_from_cells(
    row: Dict[str, Any],
    ocr_lines: List[Dict[str, Any]],
    page_w: int,
    page_h: int,
) -> None:
    """明细/变更行：用单元格文案就近匹配 OCR，避免同文案多行并集导致「逐级变大」框。

    以最稀有/最长的单元格为锚点，其余单元格只取离锚点最近的一处 OCR。
    """
    if not isinstance(row, dict) or row.get("_header_only"):
        return
    cells = _bom_row_cell_pairs(row)
    if not cells or not ocr_lines:
        _apply_ocr_box_to_row(row, ocr_lines, page_w, page_h)
        return

    by_idx: Dict[int, Dict[str, Any]] = {}
    by_text: Dict[str, List[int]] = {}
    for ln in ocr_lines:
        if not isinstance(ln, dict) or "index" not in ln:
            continue
        t = str(ln.get("text") or "").strip()
        try:
            idx = int(ln["index"])
        except (TypeError, ValueError):
            continue
        by_idx[idx] = ln
        if t:
            by_text.setdefault(t, []).append(idx)

    # 锚点：OCR 命中越少、文本越长越优先（代号/名称通常唯一）
    def _anchor_score(item: Tuple[str, str]) -> Tuple[int, int]:
        _k, s = item
        hits = len(by_text.get(s) or [])
        return (hits if hits > 0 else 10**6, -len(s))

    cells_sorted = sorted(cells, key=_anchor_score)
    anchor_val = cells_sorted[0][1]
    anchor_ids = _pick_nearest_ocr_indices(by_text.get(anchor_val) or [], [], by_idx)
    if not anchor_ids:
        # 锚点无 OCR：退回原 indices
        _apply_ocr_box_to_row(row, ocr_lines, page_w, page_h)
        return

    picked: List[int] = list(anchor_ids)
    for _k, s in cells:
        cands = by_text.get(s) or []
        if not cands:
            continue
        best = _pick_nearest_ocr_indices(cands, picked, by_idx)
        for i in best:
            if i not in picked:
                picked.append(i)

    if picked:
        row["ocr_line_indices"] = picked
        bb = _box_page_norm_from_ocr_indices(picked, ocr_lines, page_w, page_h)
        if bb is not None:
            row["box_page_norm"] = bb
            row["_box_refined_from_cells"] = True


def _strip_vlm_ocr_indices(row: Dict[str, Any]) -> None:
    for key in ("ocr_line_indices", "label_line_indices", "value_line_indices"):
        row.pop(key, None)


def _norm_tech_match_key(s: str) -> str:
    """技术要求 OCR 文本匹配键（与 GT-E 软归一口径对齐）。"""
    t = str(s or "").strip().lower()
    for a, b in (
        ("×", "x"),
        ("✕", "x"),
        ("✖", "x"),
        ("＊", "x"),
        ("*", "x"),
        ("ｘ", "x"),
        ("Ｘ", "x"),
        ("²", "2"),
        ("₂", "2"),
        ("℃", "c"),
    ):
        t = t.replace(a, b)
    t = re.sub(r"[\s\u3000]+", "", t)
    t = re.sub(r"[，,。．\.；;：:、！!？?\"'“”‘’（）()\[\]【】<>《》/／\\|]+", "", t)
    return t


def _ocr_indices_for_merged_tech_text(
    target_key: str,
    indexed_lines: List[Tuple[int, str]],
    *,
    max_span: int = 6,
) -> List[int]:
    """连续 OCR 行软键拼接后与 target_key 相等时返回行号列表。"""
    if not target_key or not indexed_lines:
        return []
    n = len(indexed_lines)
    for start in range(n):
        merged = ""
        picked: List[int] = []
        for end in range(start, min(n, start + max_span)):
            idx, text = indexed_lines[end]
            part = _norm_tech_match_key(text)
            if not part:
                continue
            merged += part
            picked.append(idx)
            if merged == target_key:
                return picked
            if len(merged) > len(target_key):
                break
    return []


def _augment_tech_indices_from_ocr_text(
    item: Dict[str, Any],
    ocr_lines: List[Dict[str, Any]],
) -> None:
    """crop_only / 缺 indices 时：用 text 软匹配 OCR 行并写入 ocr_line_indices。"""
    text = str(item.get("text") or "").strip()
    if not text or not ocr_lines:
        item.pop("ocr_line_indices", None)
        return

    indexed: List[Tuple[int, str]] = []
    by_key: Dict[str, List[int]] = {}
    for ln in ocr_lines:
        if not isinstance(ln, dict) or "index" not in ln:
            continue
        try:
            idx = int(ln["index"])
        except (TypeError, ValueError):
            continue
        raw = str(ln.get("text") or "").strip()
        indexed.append((idx, raw))
        key = _norm_tech_match_key(raw)
        if key:
            by_key.setdefault(key, []).append(idx)

    target_key = _norm_tech_match_key(text)
    if not target_key:
        item.pop("ocr_line_indices", None)
        return

    matched: List[int] = []
    for key, ids in by_key.items():
        if key == target_key:
            for i in ids:
                if i not in matched:
                    matched.append(i)

    if not matched:
        matched = _ocr_indices_for_merged_tech_text(target_key, indexed)

    if not matched:
        for idx, raw in indexed:
            lk = _norm_tech_match_key(raw)
            if not lk:
                continue
            if lk in target_key or target_key in lk:
                if idx not in matched:
                    matched.append(idx)

    if matched:
        item["ocr_line_indices"] = matched
    else:
        item.pop("ocr_line_indices", None)


def _normalize_title_line_indices(row: Dict[str, Any]) -> None:
    """标题栏：合并 label/value 分列索引与 ocr_line_indices（始终取并集）。"""

    def _as_int_list(val: Any) -> List[int]:
        if not isinstance(val, list):
            return []
        out: List[int] = []
        for x in val:
            try:
                out.append(int(x))
            except (TypeError, ValueError):
                continue
        return out

    label_ids = _as_int_list(row.get("label_line_indices"))
    value_ids = _as_int_list(row.get("value_line_indices"))
    if label_ids:
        row["label_line_indices"] = label_ids
    if value_ids:
        row["value_line_indices"] = value_ids
    merged_ids: List[int] = []
    for i in _as_int_list(row.get("ocr_line_indices")) + label_ids + value_ids:
        if i not in merged_ids:
            merged_ids.append(i)
    if merged_ids:
        row["ocr_line_indices"] = merged_ids


def _ocr_line_center(ln: Dict[str, Any]) -> Optional[Tuple[float, float]]:
    box = ln.get("box_page_norm") or ln.get("box_page")
    if not isinstance(box, list) or len(box) < 4:
        return None
    try:
        x1, y1, x2, y2 = (float(box[0]), float(box[1]), float(box[2]), float(box[3]))
    except (TypeError, ValueError):
        return None
    return ((x1 + x2) / 2.0, (y1 + y2) / 2.0)


def _pick_nearest_ocr_indices(
    candidates: List[int],
    anchor_ids: List[int],
    by_idx: Dict[int, Dict[str, Any]],
    *,
    prefer_bottom: bool = True,
) -> List[int]:
    """同文案多命中时只留一处：优先离 anchor 最近；无 anchor 则偏标题栏（偏下）。"""
    if not candidates:
        return []
    uniq: List[int] = []
    for i in candidates:
        if i not in uniq:
            uniq.append(i)
    if len(uniq) == 1:
        return uniq

    def _center(i: int) -> Optional[Tuple[float, float]]:
        ln = by_idx.get(i)
        return _ocr_line_center(ln) if isinstance(ln, dict) else None

    anchor_pts = [p for i in anchor_ids if (p := _center(i))]
    if anchor_pts:
        ax = sum(p[0] for p in anchor_pts) / len(anchor_pts)
        ay = sum(p[1] for p in anchor_pts) / len(anchor_pts)

        def _dist(i: int) -> float:
            p = _center(i)
            if not p:
                return float("inf")
            return (p[0] - ax) ** 2 + (p[1] - ay) ** 2

        return [min(uniq, key=_dist)]
    if prefer_bottom:

        def _bottom_key(i: int) -> Tuple[float, int]:
            p = _center(i)
            return (p[1] if p else -1.0, i)

        return [max(uniq, key=_bottom_key)]
    return [uniq[0]]


def _sheet_page_label_kind(label: Any) -> Optional[str]:
    """识别「第 张」/「共 张」类 label，返回 'di' | 'gong' | None。"""
    s = _title_label_norm(label).replace(" ", "")
    if s in ("第张",) or re.fullmatch(r"第\s*张", _title_label_norm(label) or ""):
        return "di"
    if s in ("共张",) or re.fullmatch(r"共\s*张", _title_label_norm(label) or ""):
        return "gong"
    lab = _title_label_norm(label)
    if lab in ("第 张", "第张") or re.fullmatch(r"第\s*张", lab):
        return "di"
    if lab in ("共 张", "共张") or re.fullmatch(r"共\s*张", lab):
        return "gong"
    return None


def _ocr_indices_for_sheet_label(
    kind: str,
    ocr_lines: List[Dict[str, Any]],
    *,
    anchor_ids: Optional[Sequence[int]] = None,
) -> List[int]:
    """页次字段定位：与固定 key「第 张」无关，按 OCR 实际切分取 id。

    - 整格一行：「第1张」「共 张」「第  张」→ 该行一个 id
    - 分词：「第」+「张」（或夹页码行）→ 多个 id 并集
    """
    by_idx: Dict[int, Dict[str, Any]] = {}
    for ln in ocr_lines or []:
        if not isinstance(ln, dict) or "index" not in ln:
            continue
        try:
            idx = int(ln["index"])
        except (TypeError, ValueError):
            continue
        by_idx[idx] = ln

    head = "第" if kind == "di" else "共"
    # 整格：第张 / 第 张 / 第1张 / 第 1 张 / 共2张 …
    combined_re = re.compile(rf"^{head}\s*(?:\d+\s*)?张$")
    combined_ns = re.compile(rf"^{head}\d*张$")

    combined: List[int] = []
    heads: List[int] = []
    zhangs: List[int] = []
    for idx, ln in by_idx.items():
        t = str(ln.get("text") or "").strip()
        if not t:
            continue
        t_nospace = re.sub(r"\s+", "", t)
        if combined_re.fullmatch(t) or combined_ns.fullmatch(t_nospace):
            combined.append(idx)
        elif t == head or t_nospace == head:
            heads.append(idx)
        elif t == "张" or t_nospace == "张":
            zhangs.append(idx)

    if combined:
        return _pick_nearest_ocr_indices(combined, list(anchor_ids or []), by_idx)

    # 「第」+「张」成对：取离 anchor 最近的 head，再取离该 head 最近的 张
    if heads:
        best_heads = _pick_nearest_ocr_indices(heads, list(anchor_ids or []), by_idx)
        out = list(best_heads)
        if zhangs and best_heads:
            best_z = _pick_nearest_ocr_indices(zhangs, best_heads, by_idx)
            for i in best_z:
                if i not in out:
                    out.append(i)
        return out
    if zhangs and anchor_ids:
        return _pick_nearest_ocr_indices(zhangs, list(anchor_ids), by_idx)
    return []


def _augment_title_indices_from_ocr_text(
    row: Dict[str, Any],
    ocr_lines: List[Dict[str, Any]],
    *,
    occupied: Optional[set] = None,
) -> None:
    """用 label/value 原文补 ocr_line_indices；同文案多处时只取离 value/已有索引最近的一处。

    避免标题栏与变更栏共用「材料」「重量」等表头时，把上方变更表头一并框进可视化。
    「第 张」「共 张」走专用 OCR 匹配（分词/整格）。
    短 label 整词未命中时，在未占用行中相邻拼字（制+图→制图）。
    """
    if not ocr_lines:
        return
    shared_occ = occupied if occupied is not None else set()
    by_idx: Dict[int, Dict[str, Any]] = {}
    by_text: Dict[str, List[int]] = {}
    for ln in ocr_lines:
        if not isinstance(ln, dict) or "index" not in ln:
            continue
        t = str(ln.get("text") or "").strip()
        try:
            idx = int(ln["index"])
        except (TypeError, ValueError):
            continue
        by_idx[idx] = ln
        if t:
            by_text.setdefault(t, []).append(idx)

    ids: List[int] = []
    raw = row.get("ocr_line_indices")
    if isinstance(raw, list):
        for x in raw:
            try:
                i = int(x)
            except (TypeError, ValueError):
                continue
            if i not in ids:
                ids.append(i)

    value_s = str(row.get("value") or "").strip() if row.get("value") is not None else ""
    label_s = str(row.get("label") or "").strip() if row.get("label") is not None else ""

    if value_s:
        v_cands = [i for i in (by_text.get(value_s) or []) if i not in shared_occ]
        v_ids = _pick_nearest_ocr_indices(v_cands, ids, by_idx)
        for i in v_ids:
            if i not in ids:
                ids.append(i)
            shared_occ.add(i)

    sheet_kind = _sheet_page_label_kind(label_s)
    if sheet_kind:
        anchors = [
            i
            for i in ids
            if str((by_idx.get(i) or {}).get("text") or "").strip() not in ("第", "共", "张", label_s)
            and not re.fullmatch(r"[第共]\s*张", str((by_idx.get(i) or {}).get("text") or "").strip())
        ]
        sheet_ids = _ocr_indices_for_sheet_label(sheet_kind, ocr_lines, anchor_ids=anchors or ids)
        # 去掉旧的页次相关 id，换上匹配结果
        def _is_sheet_ocr_text(t: str) -> bool:
            ts = str(t or "").strip()
            if ts in ("第", "共", "张"):
                return True
            if re.fullmatch(r"[第共]\s*张", ts):
                return True
            if re.sub(r"\s+", "", ts) in ("第张", "共张"):
                return True
            return False

        ids = [i for i in ids if not _is_sheet_ocr_text(str((by_idx.get(i) or {}).get("text") or ""))]
        for i in sheet_ids:
            if i not in ids:
                ids.append(i)
        if ids:
            row["ocr_line_indices"] = ids
        return

    if label_s:
        existing_label_hits = [
            i for i in ids if str((by_idx.get(i) or {}).get("text") or "").strip() == label_s
        ]
        candidates = existing_label_hits or (by_text.get(label_s) or [])
        anchors = [
            i for i in ids if str((by_idx.get(i) or {}).get("text") or "").strip() != label_s
        ]
        best = _pick_nearest_ocr_indices(candidates, anchors or ids, by_idx)
        ids = [i for i in ids if str((by_idx.get(i) or {}).get("text") or "").strip() != label_s]
        for i in best:
            if i not in ids:
                ids.append(i)
        # 整词未命中：未占用行相邻拼字（制+图→制图）
        if not best and len(re.sub(r"\s+", "", label_s)) <= 8:
            occ = set(ids) | set(shared_occ)
            free_lines = [
                ln
                for ln in ocr_lines
                if isinstance(ln, dict)
                and "index" in ln
                and int(ln["index"]) not in occ
            ]
            # 阅读序
            def _rk(ln: Dict[str, Any]) -> Tuple[float, float, int]:
                box = ln.get("box_page_norm") or ln.get("box_page")
                try:
                    ii = int(ln["index"])
                except (TypeError, ValueError):
                    ii = 0
                if isinstance(box, (list, tuple)) and len(box) >= 4:
                    try:
                        x1, y1, x2, y2 = float(box[0]), float(box[1]), float(box[2]), float(box[3])
                        return ((y1 + y2) / 2.0, (x1 + x2) / 2.0, ii)
                    except (TypeError, ValueError):
                        pass
                return (0.0, 0.0, ii)

            free_lines.sort(key=_rk)
            target = re.sub(r"[\s\u3000]+", "", label_s)
            texts = [re.sub(r"[\s\u3000]+", "", str(ln.get("text") or "").strip()) for ln in free_lines]
            idxs: List[int] = []
            for ln in free_lines:
                try:
                    idxs.append(int(ln["index"]))
                except (TypeError, ValueError):
                    idxs.append(-1)
            n = len(free_lines)
            found: List[int] = []
            for win in range(min(len(target), n), 0, -1):
                for i0 in range(0, n - win + 1):
                    if any(idxs[i0 + k] < 0 for k in range(win)):
                        continue
                    if "".join(texts[i0 : i0 + win]) == target:
                        found = [idxs[i0 + k] for k in range(win)]
                        break
                if found:
                    break
            for i in found:
                if i not in ids:
                    ids.append(i)

    if ids:
        row["ocr_line_indices"] = ids


def _strip_vlm_spatial_fields(row: Dict[str, Any]) -> None:
    for key in ("box_page_norm", "box_page", "box_crop", "box", "is_inferred"):
        row.pop(key, None)


def finalize_vlm_result(
    vlm_obj: Dict[str, Any],
    ocr_lines: List[Dict[str, Any]],
    page_w: int,
    page_h: int,
    *,
    crop_only: bool = False,
) -> Dict[str, Any]:
    """方案二：剥离 VLM 坐标，仅由 OCR 行号绑定 box_page_norm。

    crop_only=True 时先丢弃 VLM 的 ocr_line_indices，再按 label/value/cell/text 回绑 OCR。
    """
    out = json.loads(json.dumps(vlm_obj, ensure_ascii=False))

    for key in ("title_block", "bom", "revisions", "additional_block"):
        rows = out.get(key)
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict):
                    _strip_vlm_spatial_fields(row)
                    if crop_only:
                        _strip_vlm_ocr_indices(row)
    tech0 = out.get("technical_requirements")
    if isinstance(tech0, list):
        for item in tech0:
            if isinstance(item, dict):
                _strip_vlm_spatial_fields(item)
                if crop_only:
                    _strip_vlm_ocr_indices(item)

    out = sanitize_vlm_result_rows(out, ocr_lines=ocr_lines)

    for key in ("title_block", "additional_block"):
        rows = out.get(key)
        if isinstance(rows, list):
            occupied: set = set()
            for row in rows:
                if isinstance(row, dict):
                    _normalize_title_line_indices(row)
                    _augment_title_indices_from_ocr_text(row, ocr_lines, occupied=occupied)
                    for x in row.get("ocr_line_indices") or []:
                        try:
                            occupied.add(int(x))
                        except (TypeError, ValueError):
                            continue
                    _apply_ocr_box_to_row(row, ocr_lines, page_w, page_h)

    for key in ("bom", "revisions"):
        rows = out.get(key)
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict):
                    refine_bom_row_box_from_cells(row, ocr_lines, page_w, page_h)
                    if not row.get("box_page_norm") and row.get("ocr_line_indices"):
                        _apply_ocr_box_to_row(row, ocr_lines, page_w, page_h)

    tech = out.get("technical_requirements")
    if isinstance(tech, list):
        normalized: List[Any] = []
        for item in tech:
            if isinstance(item, str):
                item = {"text": item, "ocr_line_indices": []}
            if isinstance(item, dict):
                if crop_only or not item.get("ocr_line_indices"):
                    _augment_tech_indices_from_ocr_text(item, ocr_lines)
                _apply_ocr_box_to_row(item, ocr_lines, page_w, page_h)
                normalized.append(item)
                continue
            normalized.append(item)
        out["technical_requirements"] = normalized
    return out


enrich_vlm_result_with_boxes = finalize_vlm_result


def recompute_merged_boxes_from_ocr_data(
    merged: Dict[str, Any],
    ocr_data_by_crop: Dict[str, Any],
) -> None:
    """合并多裁片后，用 stage3 OCR 重新校正全部 box_page_norm。"""
    tb = merged.get("title_block")
    if isinstance(tb, list):
        cleaned: List[Any] = []
        for row in tb:
            if isinstance(row, dict):
                if row.get("is_inferred"):
                    continue
                row.pop("is_inferred", None)
            cleaned.append(row)
        merged["title_block"] = cleaned

    page_w = int((merged.get("page_size") or {}).get("width") or 0)
    page_h = int((merged.get("page_size") or {}).get("height") or 0)

    def lines_for(crop_id: Optional[str]) -> List[Dict[str, Any]]:
        if not crop_id:
            return []
        payload = ocr_data_by_crop.get(crop_id) or {}
        return list(payload.get("lines") or [])

    # 按 crop 共享占用，避免同裁片多字段抢同一 OCR 行
    occ_by_crop: Dict[str, set] = {}
    for row in list(merged.get("title_block") or []) + list(merged.get("additional_block") or []):
        if not isinstance(row, dict):
            continue
        cid = str(row.get("_source_crop") or "")
        lines = lines_for(row.get("_source_crop"))
        occ = occ_by_crop.setdefault(cid, set())
        _normalize_title_line_indices(row)
        _augment_title_indices_from_ocr_text(row, lines, occupied=occ)
        for x in row.get("ocr_line_indices") or []:
            try:
                occ.add(int(x))
            except (TypeError, ValueError):
                continue
        _apply_ocr_box_to_row(row, lines, page_w, page_h)

    for key in ("bom", "revisions"):
        for row in merged.get(key) or []:
            if isinstance(row, dict):
                lines = lines_for(row.get("_source_crop"))
                refine_bom_row_box_from_cells(row, lines, page_w, page_h)
                if not row.get("box_page_norm") and row.get("ocr_line_indices"):
                    _apply_ocr_box_to_row(row, lines, page_w, page_h)

    tech = merged.get("technical_requirements")
    if isinstance(tech, list):
        for item in tech:
            if isinstance(item, dict):
                lines = lines_for(item.get("_source_crop"))
                if not item.get("ocr_line_indices"):
                    _augment_tech_indices_from_ocr_text(item, lines)
                _apply_ocr_box_to_row(item, lines, page_w, page_h)


def _expand_bbox_x_to_crop(
    bb: Optional[List[float]],
    crop_bb: Optional[List[float]],
) -> Optional[List[float]]:
    """明细行：x 扩到所属 table crop 左右边，y 不变（与评测台展示一致）。"""
    if not bb or len(bb) < 4:
        return bb
    if not crop_bb or len(crop_bb) < 4:
        return [float(x) for x in bb[:4]]
    return [
        float(crop_bb[0]),
        float(bb[1]),
        float(crop_bb[2]),
        float(bb[3]),
    ]


def expand_merged_bom_boxes_x_to_crop(
    merged: Dict[str, Any],
    crop_metas: Optional[List[Dict[str, Any]]] = None,
) -> None:
    """将明细行 ``box_page_norm`` 的 x 扩到所属 table crop（落盘一次，前后端共用）。

    - 只改 ``bom`` 行级框；列级 ``*_box_page_norm``、变更栏等不动。
    - 须在 ``recompute_merged_boxes_from_ocr_data`` 之后调用（OCR 精炼后再扩）。
    - 幂等：已扩过再扩结果不变。
    """
    if not crop_metas:
        return
    page_w = int((merged.get("page_size") or {}).get("width") or 0)
    page_h = int((merged.get("page_size") or {}).get("height") or 0)
    crop_norm: Dict[str, List[float]] = {}
    for meta in crop_metas:
        if not isinstance(meta, dict):
            continue
        cid = str(meta.get("crop_id") or "")
        xyxy = meta.get("page_xyxy") or meta.get("source_xyxy")
        if not cid or not isinstance(xyxy, (list, tuple)) or len(xyxy) < 4:
            continue
        pw = page_w or int(float(meta.get("page_width") or 0))
        ph = page_h or int(float(meta.get("page_height") or 0))
        if pw <= 0 or ph <= 0:
            continue
        try:
            crop_norm[cid] = _norm_box_page_pixel(
                [float(xyxy[0]), float(xyxy[1]), float(xyxy[2]), float(xyxy[3])],
                pw,
                ph,
            )
        except (TypeError, ValueError):
            continue
    if not crop_norm:
        return
    for row in merged.get("bom") or []:
        if not isinstance(row, dict):
            continue
        bb = row.get("box_page_norm")
        if not isinstance(bb, (list, tuple)) or len(bb) < 4:
            continue
        cid = str(row.get("_source_crop") or "")
        crop_bb = crop_norm.get(cid)
        if not crop_bb:
            continue
        row["box_page_norm"] = _expand_bbox_x_to_crop([float(x) for x in bb[:4]], crop_bb)


def merge_page_results(vlm_results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """把一页内多个裁片的 VLM 结果拼成整页文本区。

    整合约定：
    - table：按打标后抽出的 title/bom/revisions/additional_block list 追加；纯 other 跳过的裁片无行可并；
    - note：一律视为技术要求，并入 technical_requirements；
    - 每行打 ``_source_crop``；sources 记录 tags / skipped，便于溯源；
    - bom：合并后用主列合法表头重映射续列（bom_body_only）误用数据当 key 的行。
    """
    merged: Dict[str, Any] = {
        "title_block": [],
        "bom": [],
        "revisions": [],
        "additional_block": [],
        "technical_requirements": [],
        "sources": [],
    }
    for item in vlm_results:
        src = item.get("crop_id")
        region = item.get("region_type")
        result = item.get("result") if isinstance(item.get("result"), dict) else {}
        tags = list(item.get("tags") or [])
        merged["sources"].append(
            {
                "crop_id": src,
                "region_type": region,
                "tags": tags,
                "skipped": bool(item.get("skipped")),
                "error": item.get("error"),
            }
        )
        if item.get("skipped"):
            continue

        if region == "table":
            # 多 table 裁片：同一 key 的行列表直接 extend（不修改上游 result）
            for key in ("title_block", "bom", "revisions", "additional_block"):
                val = result.get(key)
                if isinstance(val, list):
                    for row in val:
                        if isinstance(row, dict):
                            row = dict(row)
                            row["_source_crop"] = src
                        merged[key].append(row)
        elif region == "note":
            tech = result.get("technical_requirements")
            if tech is None:
                tech = []
            if isinstance(tech, list):
                for t in tech:
                    if isinstance(t, dict):
                        row = dict(t)
                        row["_source_crop"] = src
                        merged["technical_requirements"].append(row)
                    elif isinstance(t, str) and t.strip():
                        merged["technical_requirements"].append({"text": t, "_source_crop": src})
            elif isinstance(tech, str) and tech.strip():
                merged["technical_requirements"].append({"text": tech, "_source_crop": src})

    if not merged["technical_requirements"]:
        merged["technical_requirements"] = None
    # 主列合法表头 → 重映射续列误用数据当 key 的行（跨切片续表）
    align_merged_bom_headers(merged)
    normalize_bom_nested_weight_keys(merged.get("bom"))
    reorder_bom_remark_after_weight(merged.get("bom"))
    strip_revision_headers_from_title_block(merged)
    return merged


# 进程内复用远程 OCR 客户端
_PADDLEOCR_ENGINE: Any = None
_PADDLEOCR_LOCK = threading.Lock()


def create_paddleocr_engine() -> Any:
    """创建或复用本进程的 OCR 引擎（默认走 AI 模型服务 HTTP）。"""
    global _PADDLEOCR_ENGINE
    if _PADDLEOCR_ENGINE is not None:
        return _PADDLEOCR_ENGINE

    with _PADDLEOCR_LOCK:
        if _PADDLEOCR_ENGINE is not None:
            return _PADDLEOCR_ENGINE
        from pipeline_shared.ai_model_client import RemoteTextOcrEngine, timeout_sec

        _PADDLEOCR_ENGINE = RemoteTextOcrEngine(timeout=timeout_sec())
        return _PADDLEOCR_ENGINE


def create_layout_model(weights: Path) -> Any:
    """版面检测已迁到 AI 模型服务，禁止本进程加载权重。"""
    del weights
    raise RuntimeError(
        "版面检测已迁到 AI 模型服务，请传 layout_api=default_layout_api()，勿在本进程加载权重"
    )


def release_gpu_cache(*, reason: str = "") -> None:
    """任务结束后回收本进程缓存；GPU 推理已迁出，此处仅 gc。"""
    import gc

    gc.collect()
    if reason:
        try:
            print(f"[gpu-cache] skipped after {reason} (推理在 AI 模型服务)", flush=True)
        except Exception:
            pass


def run_layout_stage(
    page_img: Image.Image,
    model: Any,
    stage_dir: Path,
    imgsz: int,
    conf: float,
    *,
    layout_api: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    page_path = stage_dir / "_layout_infer.png"
    page_img.save(page_path)
    if layout_api and layout_api.get("base_url"):
        from pipeline_shared.layout_client import fetch_layout_detections

        detections = fetch_layout_detections(
            str(page_path),
            base_url=str(layout_api["base_url"]),
            conf=float(layout_api.get("conf") if layout_api.get("conf") is not None else conf),
            mode=str(layout_api.get("mode") or "upload"),
            timeout_sec=int(layout_api.get("timeout_sec") or 180),
        )
    else:
        from pipeline_shared.ai_model_client import default_layout_api
        from pipeline_shared.layout_client import fetch_layout_detections

        api = default_layout_api()
        detections = fetch_layout_detections(
            str(page_path),
            base_url=str(api["base_url"]),
            conf=conf,
            mode=str(api.get("mode") or "upload"),
            timeout_sec=int(api.get("timeout_sec") or 180),
        )
    h, w = page_img.height, page_img.width
    payload = {"width": w, "height": h, "detection_count": len(detections), "detections": detections}
    _write_json(stage_dir / "detections.json", payload)
    draw_layout_vis(page_img, detections).save(stage_dir / "layout_vis.png")
    page_path.unlink(missing_ok=True)
    return detections


def process_one_page(
    src: RasterPageSource,
    page_dir: Path,
    layout_model: Any,
    ocr_engine: Any,
    vlm_demo: Any,
    api_base: str,
    model_name: str,
    api_token: str,
    dpi: int,
    skip_vlm: bool,
    status_callback: Optional[Callable[[str], None]] = None,
    *,
    layout_api: Optional[Dict[str, Any]] = None,
    notes_only: bool = False,
    ocr_payload_fn: Optional[Callable[[Path, Dict[str, Any]], Dict[str, Any]]] = None,
    cad_text_json_path: Optional[str | Path] = None,
    cad_ocr_force_paddle_regions: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """单页编排：Layout→裁切→打标→条件 OCR→按标签抽取→merged.json（阻塞至本页完成）。

    输入：光栅页 ``src``、本页输出目录 ``page_dir``、已加载的 layout/OCR/VLM。
    输出：``{"metrics","merged","crop_metas","vlm_results"}``；产物见模块 docstring 阶段树。
    - table：裁片原图打标；纯 other 跳过 OCR+抽取；有内容标签再 OCR→抽取
    - note：固定技术要求，始终 OCR→抽取
    - 整合仅追加，不改各裁片 result
    - ``notes_only=True``：只保留 note 裁片（供 PRT 等只补技术要求的调用方，跳过 table 打标/抽取）
    - ``ocr_payload_fn`` / ``cad_text_json_path``：Stage3 平替 PaddleOCR（DWG CAD 字）
    - ``cad_ocr_force_paddle_regions``：CAD 平替开启时，这些 region_type（如 note）仍强制 PaddleOCR
    """
    def notify(msg: str) -> None:
        if status_callback:
            status_callback(msg)

    page_t0 = time.perf_counter()
    # 与 [计时:openai] 一样走 stdout，本机栈 text-extract-worker.log 可直接跟读
    _log(f"[阶段计时] 开始 page_dir={page_dir}")

    def _mark_stage(name: str, extra: Optional[Dict[str, Any]] = None) -> float:
        """记录子阶段耗时到 metrics，并 notify / stdout「耗时 Xs」。"""
        sec = round(time.perf_counter() - _mark_stage._t0, 3)  # type: ignore[attr-defined]
        payload: Dict[str, Any] = {"sec": sec}
        if extra:
            payload.update(extra)
        metrics["stages"][name] = payload
        crop_hint = ""
        by_crop = payload.get("by_crop_sec")
        if isinstance(by_crop, dict) and by_crop:
            crop_hint = " · " + ", ".join(
                f"{k}={float(v):.3f}s" for k, v in by_crop.items() if v is not None
            )
        line = f"[{name}] 耗时 {sec:.3f}s{crop_hint}"
        _log(f"[阶段计时] {line}")
        notify(f"  {line}")
        _mark_stage._t0 = time.perf_counter()  # type: ignore[attr-defined]
        return sec

    # stage0：PDF/图 → page.png（后续框坐标都在此像素系）
    stage0 = page_dir / "stage0_page"
    stage0.mkdir(parents=True, exist_ok=True)
    _mark_stage._t0 = time.perf_counter()  # type: ignore[attr-defined]
    page_img = render_source_to_pil(src, dpi=dpi)
    page_img.save(stage0 / "page.png")
    page_w, page_h = page_img.size
    metrics: Dict[str, Any] = {"stages": {}}
    _mark_stage("render", {"page_wh": [page_w, page_h]})
    try:
        notify(f"渲染完成 {page_w}x{page_h}px")

        # CAD text.json 平替 OCR：须在渲染后按实际像素尺度建映射
        force_paddle_regions = {
            str(x).strip().lower()
            for x in (cad_ocr_force_paddle_regions or [])
            if str(x).strip()
        }
        if ocr_payload_fn is None and cad_text_json_path:
            from text_extract_service.dwg_text.cad_as_ocr import make_cad_ocr_fn

            ocr_payload_fn = make_cad_ocr_fn(
                cad_text_json_path,
                src.path,
                page_index_0=int(src.page_index_0),
                page_w_px=page_w,
                page_h_px=page_h,
            )
            notify(f"Stage3 OCR 源=CAD text.json ({cad_text_json_path})")
            if force_paddle_regions:
                notify(
                    "Stage3 CAD 平替下强制 Paddle 的区域: "
                    + ", ".join(sorted(force_paddle_regions))
                )
        if ocr_payload_fn is not None and force_paddle_regions and ocr_engine is None and RUN_OCR:
            ocr_engine = create_paddleocr_engine()
            notify("Stage3 已为强制 Paddle 区域加载 PaddleOCR 引擎")

        # stage1：RT-DETR 检出 drawing/table/note；多块 table 会各自成框
        detections: List[Dict[str, Any]] = []
        if RUN_LAYOUT:
            notify("Stage1 版面检测…")
            stage1 = page_dir / "stage1_layout"
            stage1.mkdir(parents=True, exist_ok=True)
            detections = run_layout_stage(
                page_img,
                layout_model,
                stage1,
                LAYOUT_IMGSZ,
                LAYOUT_CONF,
                layout_api=layout_api,
            )
            _mark_stage("layout", {"detection_count": len(detections)})
            notify(f"  检出 {len(detections)} 框")
        else:
            det_path = page_dir / "stage1_layout" / "detections.json"
            if det_path.is_file():
                detections = json.loads(det_path.read_text(encoding="utf-8")).get("detections") or []
            _mark_stage("layout", {"detection_count": len(detections), "from_cache": True})
    except Exception:
        raise

    # stage2：每个 table/note 框裁成独立 crop（table_00、table_01…）
    stage2 = page_dir / "stage2_crops"
    stage2.mkdir(parents=True, exist_ok=True)
    crops = build_crops_from_layout(detections, page_w, page_h, CROP_PAD_PX)
    if notes_only:
        before = len(crops)
        crops = [c for c in crops if str(c.region_type).lower() == "note"]
        notify(f"Stage2 notes_only：裁片 {before} → {len(crops)}（仅 note）")
    crop_metas: List[Dict[str, Any]] = []
    for crop in crops:
        meta = save_crop(page_img, crop, stage2)
        crop_metas.append(meta)
    _mark_stage(
        "crops",
        {
            "count": len(crop_metas),
            "crop_ids": [m["crop_id"] for m in crop_metas],
            "notes_only": bool(notes_only),
        },
    )
    notify(f"Stage2 裁切 {len(crop_metas)} 个区域")

    stage3 = page_dir / "stage3_ocr"
    stage3.mkdir(parents=True, exist_ok=True)
    stage4 = page_dir / "stage4_vlm"
    stage4.mkdir(parents=True, exist_ok=True)

    page_1 = src.page_1based
    total_pages = src.total_pages
    ocr_payloads: Dict[str, Dict[str, Any]] = {}
    tags_by_crop: Dict[str, List[str]] = {}
    tag_metrics_by_crop: Dict[str, Dict[str, Any]] = {}
    tag_stats: Dict[str, Any] = {
        "table_tagged": 0,
        "table_skipped_other": 0,
        "ocr_skipped_other": 0,
        "note": 0,
    }
    vlm_results: List[Dict[str, Any]] = []

    # —— 打标（table 用裁片原图，先于 OCR；note 固定标签）——
    if RUN_VLM and not skip_vlm:
        notify("Stage4a VLM 打标（先于 OCR）…")
        _mark_stage._t0 = time.perf_counter()  # type: ignore[attr-defined]
        tag_crop_secs: Dict[str, float] = {}
        fewshot_uris: List[str] = []
        fewshot_caps: List[Dict[str, Any]] = []
        try:
            from text_extract_service.pipeline.table_tag_fewshot import (
                load_table_tag_fewshot_images,
            )

            fewshot_uris, fewshot_caps = load_table_tag_fewshot_images()
            if fewshot_uris:
                notify(
                    f"  table 打标 few-shot 轻量启用：{len(fewshot_uris)} 张示例"
                    f"（总览/附加栏）+ 1 张待判"
                )
        except Exception as e:
            notify(f"  table 打标 few-shot 加载失败，回退无示例图: {e}")
            fewshot_uris, fewshot_caps = [], []
        for meta in crop_metas:
            cid = meta["crop_id"]
            region = str(meta.get("region_type") or "")
            if region == "note":
                tags_by_crop[cid] = [TAG_TECH]
                tag_stats["note"] += 1
                _write_json(
                    stage4 / f"{cid}_tags.json",
                    {"crop_id": cid, "region_type": region, "tags": [TAG_TECH], "fixed": True},
                )
                continue
            if region != "table":
                tags_by_crop[cid] = [TAG_OTHER]
                continue
            crop_path = stage2 / meta["crop_path"]
            crop_t0 = time.perf_counter()
            try:
                crop_img = Image.open(crop_path).convert("RGB")
                b64_tag = _pil_to_base64_uri(crop_img)
                tag_prompt = build_table_tag_vlm_prompt(
                    page_1,
                    total_pages,
                    None,
                    meta,
                    fewshot_captions=fewshot_caps,
                )
                tag_images = list(fewshot_uris) + [b64_tag] if fewshot_uris else [b64_tag]
                tag_parsed, tag_vm, tag_raw = _call_vlm_json(
                    vlm_demo,
                    b64=b64_tag,
                    prompt=tag_prompt,
                    api_base=api_base,
                    model_name=model_name,
                    api_token=api_token,
                    notify=notify,
                    timing_label=f"vlm_{cid}_tag",
                    image_uris=tag_images,
                )
                tags = normalize_table_tags(tag_parsed)
                tags_by_crop[cid] = tags
                tag_metrics_by_crop[cid] = tag_vm if isinstance(tag_vm, dict) else {}
                tag_stats["table_tagged"] += 1
                _write_json(
                    stage4 / f"{cid}_tags.json",
                    {
                        "crop_id": cid,
                        "region_type": region,
                        "tags": tags,
                        "raw": tag_parsed,
                        "metrics": tag_vm,
                        "tag_before_ocr": True,
                        "fewshot_n": len(fewshot_uris),
                    },
                )
                _write_text(stage4 / f"{cid}_tag_raw.txt", tag_raw)
                crop_sec = round(time.perf_counter() - crop_t0, 3)
                tag_crop_secs[cid] = crop_sec
                notify(f"  {cid} 打标 → {tags}（{crop_sec:.3f}s）")
            except Exception as e:
                tags_by_crop[cid] = [TAG_OTHER]
                crop_sec = round(time.perf_counter() - crop_t0, 3)
                tag_crop_secs[cid] = crop_sec
                notify(f"  {cid} 打标失败，降级 other（{crop_sec:.3f}s）: {e}")
                _write_json(
                    stage4 / f"{cid}_tags.json",
                    {
                        "crop_id": cid,
                        "region_type": region,
                        "tags": [TAG_OTHER],
                        "error": str(e),
                        "tag_before_ocr": True,
                    },
                )
        # 后处理（几何类规则 + 可选复判；OCR 类规则在 Stage3 后再跑）
        try:
            from text_extract_service.pipeline.table_tag_postprocess import (
                load_tag_postprocess_config,
                run_tag_postprocess_pass,
            )

            pp_cfg = load_tag_postprocess_config()
            if pp_cfg.enabled:
                meta_by_id = {str(m.get("crop_id") or ""): m for m in crop_metas}

                def _rejudge_page(cid: str, reasons: List[str]) -> List[str]:
                    meta = meta_by_id.get(cid) or {}
                    crop_path = stage2 / meta["crop_path"]
                    crop_img = Image.open(crop_path).convert("RGB")
                    b64_tag = _pil_to_base64_uri(crop_img)
                    tag_prompt = build_table_tag_vlm_prompt(
                        page_1,
                        total_pages,
                        None,
                        meta,
                        fewshot_captions=fewshot_caps,
                        rejudge_hints=reasons or None,
                    )
                    tag_images = (
                        list(fewshot_uris) + [b64_tag] if fewshot_uris else [b64_tag]
                    )
                    tag_parsed, tag_vm, tag_raw = _call_vlm_json(
                        vlm_demo,
                        b64=b64_tag,
                        prompt=tag_prompt,
                        api_base=api_base,
                        model_name=model_name,
                        api_token=api_token,
                        notify=notify,
                        timing_label=f"vlm_{cid}_tag_rejudge",
                        image_uris=tag_images,
                    )
                    new_tags = normalize_table_tags(tag_parsed)
                    tag_metrics_by_crop[cid] = (
                        tag_vm if isinstance(tag_vm, dict) else {}
                    )
                    _write_json(
                        stage4 / f"{cid}_tags_rejudge.json",
                        {
                            "crop_id": cid,
                            "tags": new_tags,
                            "raw": tag_parsed,
                            "rejudge_reasons": reasons,
                        },
                    )
                    _write_text(stage4 / f"{cid}_tag_rejudge_raw.txt", tag_raw)
                    return new_tags

                pp_out = run_tag_postprocess_pass(
                    crop_metas=crop_metas,
                    tags_by_crop=tags_by_crop,
                    cfg=pp_cfg,
                    rejudge_fn=_rejudge_page if pp_cfg.rejudge else None,
                    notify=notify,
                )
                tag_stats["postprocess"] = {
                    "anomaly_n": len(pp_out.get("anomalies") or []),
                    "auto_fixed_n": len(pp_out.get("auto_fixed") or {}),
                    "rejudged_n": len(pp_out.get("rejudged") or {}),
                }
        except Exception as e:
            notify(f"  table 打标后处理跳过: {e}")
        _mark_stage("vlm_tag", {"by_crop_sec": tag_crop_secs, **tag_stats})
    elif skip_vlm:
        # 跳过 VLM 时仍跑全量 OCR（兼容 --skip-vlm）
        for meta in crop_metas:
            region = str(meta.get("region_type") or "")
            cid = meta["crop_id"]
            if region == "note":
                tags_by_crop[cid] = [TAG_TECH]
            elif region == "table":
                tags_by_crop[cid] = list(TABLE_CONTENT_TAGS)
            else:
                tags_by_crop[cid] = [TAG_OTHER]

    def _crop_needs_ocr(meta: Dict[str, Any]) -> bool:
        region = str(meta.get("region_type") or "")
        cid = meta["crop_id"]
        if region == "note":
            return True
        if region == "table":
            if skip_vlm or not RUN_VLM:
                return True
            return table_tags_need_extract(tags_by_crop.get(cid) or [])
        return False

    # —— 条件 OCR：纯 other 的 table 不跑；可注入 CAD 平替（指定区域仍可强制 Paddle）——
    if RUN_OCR:
        default_ocr_label = "CAD text.json" if ocr_payload_fn is not None else "PaddleOCR"
        notify(f"Stage3 {default_ocr_label}（按打标条件）…")
        _mark_stage._t0 = time.perf_counter()  # type: ignore[attr-defined]
        ocr_crop_secs: Dict[str, float] = {}
        for meta in crop_metas:
            cid = meta["crop_id"]
            crop_path = stage2 / meta["crop_path"]
            tags = tags_by_crop.get(cid) or []
            crop_t0 = time.perf_counter()
            if not _crop_needs_ocr(meta):
                stub = {
                    "crop_id": cid,
                    "lines": [],
                    "line_count": 0,
                    "skipped": True,
                    "skip_reason": "tags_other_only",
                    "tags": tags,
                }
                ocr_payloads[cid] = stub
                _write_json(stage3 / f"{cid}_ocr.json", stub)
                tag_stats["ocr_skipped_other"] += 1
                tag_stats["table_skipped_other"] += 1
                ocr_crop_secs[cid] = round(time.perf_counter() - crop_t0, 3)
                notify(f"  {cid}: 纯 other，跳过 OCR")
                continue
            region = str(meta.get("region_type") or "").strip().lower()
            force_paddle = bool(force_paddle_regions) and region in force_paddle_regions
            if ocr_payload_fn is not None and not force_paddle:
                ocr_payload = ocr_payload_fn(crop_path, meta)
                ocr_label = "CAD text.json"
            else:
                if ocr_engine is None:
                    raise RuntimeError("Stage3 需要 PaddleOCR 引擎，或传入 ocr_payload_fn")
                ocr_payload = run_ocr_on_crop(ocr_engine, crop_path, meta, OCR_MIN_SCORE)
                ocr_label = "PaddleOCR" + (f"(force:{region})" if force_paddle else "")
            if isinstance(ocr_payload, dict):
                ocr_payload.setdefault("ocr_engine", ocr_label)
            ocr_payloads[cid] = ocr_payload
            _write_json(stage3 / f"{cid}_ocr.json", ocr_payload)
            vlm_opts = resolve_stage4b_vlm_options(tags, region_type=region)
            prepare_vlm_input_image(
                crop_path,
                ocr_payload,
                stage3,
                cid,
                use_dual_panel=vlm_opts["use_dual_panel"],
            )
            draw_ocr_vis(crop_path, ocr_payload, stage3 / f"{cid}_ocr_vis.png")
            crop_sec = round(time.perf_counter() - crop_t0, 3)
            ocr_crop_secs[cid] = crop_sec
            mode = vlm_opts["vlm_image"]
            notify(
                f"  {cid}: {ocr_payload.get('line_count', 0)} 行 {ocr_label}"
                f"（{crop_sec:.3f}s, vlm={mode}）"
            )
        _mark_stage(
            "ocr",
            {
                "by_crop_sec": ocr_crop_secs,
                "crops": {
                    cid: {
                        "line_count": p.get("line_count", 0),
                        "skipped": bool(p.get("skipped")),
                    }
                    for cid, p in ocr_payloads.items()
                },
            },
        )
        # OCR 就绪后：OCR 类自动纠偏（不复判；几何复判已在打标后做过）
        try:
            from text_extract_service.pipeline.table_tag_postprocess import (
                apply_auto_fixes,
                detect_tag_anomalies,
                load_tag_postprocess_config,
            )

            pp_cfg = load_tag_postprocess_config()
            need_ocr_fix = pp_cfg.enabled and (
                pp_cfg.rules.get("bom_vs_body_ocr")
                or pp_cfg.rules.get("title_add_bom_ocr")
            )
            if need_ocr_fix:
                ocr_by = {
                    cid: (payload.get("lines") or [])
                    for cid, payload in ocr_payloads.items()
                }
                anoms = detect_tag_anomalies(
                    crop_metas=crop_metas,
                    tags_by_crop=tags_by_crop,
                    cfg=pp_cfg,
                    ocr_by_crop=ocr_by,
                )
                ocr_anoms = [
                    a
                    for a in anoms
                    if a.rule in ("bom_vs_body_ocr", "title_add_bom_ocr")
                    and a.action == "auto_fix"
                ]
                fixed = apply_auto_fixes(tags_by_crop, ocr_anoms)
                for cid, tags in fixed.items():
                    notify(f"  后处理 OCR 纠偏 {cid} → {tags}")
                    _write_json(
                        stage4 / f"{cid}_tags.json",
                        {
                            "crop_id": cid,
                            "region_type": "table",
                            "tags": tags,
                            "postprocess_ocr": True,
                        },
                    )
        except Exception as e:
            notify(f"  OCR 后处理纠偏跳过: {e}")

    if not ocr_payloads and stage3.is_dir():
        for json_f in stage3.glob("*_ocr.json"):
            cid = json_f.stem.replace("_ocr", "")
            try:
                ocr_payloads[cid] = json.loads(json_f.read_text(encoding="utf-8"))
            except Exception:
                pass

    # —— 按标签抽取（other 已跳过 OCR，此处只落 skipped 结果）——
    # 主列 bom 先抽，续列 bom_body_only 后抽，便于注入主列表头
    if RUN_VLM and not skip_vlm:
        notify("Stage4b VLM 按标签抽取…")
        _mark_stage._t0 = time.perf_counter()  # type: ignore[attr-defined]
        extract_crop_secs: Dict[str, float] = {}
        canonical_bom_headers: List[str] = []

        def _extract_order_key(m: Dict[str, Any]) -> Tuple[int, str]:
            cid0 = str(m.get("crop_id") or "")
            tags0 = tags_by_crop.get(cid0) or []
            body = TAG_BOM_BODY_ONLY in tags0 and TAG_BOM not in tags0
            return (1 if body else 0, cid0)

        for meta in sorted(crop_metas, key=_extract_order_key):
            cid = meta["crop_id"]
            region = str(meta.get("region_type") or "")
            crop_path = stage2 / meta["crop_path"]
            tags = list(tags_by_crop.get(cid) or [])
            ocr_lines = (ocr_payloads.get(cid) or {}).get("lines") or []
            ocr_payload = ocr_payloads.get(cid) or {"lines": ocr_lines}
            entry: Dict[str, Any] = {
                "crop_id": cid,
                "region_type": region,
                "tags": tags,
                "skipped": False,
                "result": {},
                "metrics": {},
            }
            crop_t0 = time.perf_counter()
            try:
                vlm_opts = resolve_stage4b_vlm_options(tags, region_type=region)
                crop_only = bool(vlm_opts["crop_only"])
                use_dual = bool(vlm_opts["use_dual_panel"])
                if region == "note":
                    vlm_input_path = prepare_vlm_input_image(
                        crop_path, ocr_payload, stage3, cid, use_dual_panel=use_dual
                    )
                    b64 = _pil_to_base64_uri(Image.open(vlm_input_path).convert("RGB"))
                    prompt = build_note_grounded_vlm_prompt(
                        page_1,
                        total_pages,
                        ocr_lines,
                        meta,
                        use_dual_panel=use_dual,
                        crop_only=crop_only,
                    )
                    parsed, vm, raw = _call_vlm_json(
                        vlm_demo,
                        b64=b64,
                        prompt=prompt,
                        api_base=api_base,
                        model_name=model_name,
                        api_token=api_token,
                        notify=notify,
                        timing_label=f"vlm_{cid}_note",
                    )
                    filtered = filter_vlm_result_by_tags(parsed, tags, region="note")
                    enriched = finalize_vlm_result(
                        filtered, ocr_lines, page_w, page_h, crop_only=crop_only
                    )
                    entry["result"] = enriched
                    entry["structure_extract_mode"] = vlm_opts["structure_extract_mode"]
                    entry["use_dual_panel"] = use_dual
                    entry["vlm_image"] = vlm_opts["vlm_image"]
                    entry["metrics"] = {"extract": vm}
                    _write_json(stage4 / f"{cid}_result.json", enriched)
                    _write_text(stage4 / f"{cid}_vlm_raw.txt", raw)
                    crop_sec = round(time.perf_counter() - crop_t0, 3)
                    extract_crop_secs[cid] = crop_sec
                    notify(
                        f"  {cid} note→技术要求 完成"
                        f"（{crop_sec:.3f}s, vlm={vlm_opts['vlm_image']}）"
                    )

                elif region == "table":
                    tag_vm = tag_metrics_by_crop.get(cid) or {}
                    if not table_tags_need_extract(tags):
                        entry["skipped"] = True
                        entry["result"] = {}
                        entry["metrics"] = {"tag": tag_vm}
                        _write_json(
                            stage4 / f"{cid}_result.json",
                            {
                                "skipped": True,
                                "tags": tags,
                                "reason": "tags_other_only",
                                "ocr_skipped": True,
                            },
                        )
                        crop_sec = round(time.perf_counter() - crop_t0, 3)
                        extract_crop_secs[cid] = crop_sec
                        notify(f"  {cid} 纯 other，跳过抽取（{crop_sec:.3f}s）")
                    else:
                        vlm_input_path = prepare_vlm_input_image(
                            crop_path,
                            ocr_payload,
                            stage3,
                            cid,
                            use_dual_panel=use_dual,
                        )
                        b64 = _pil_to_base64_uri(Image.open(vlm_input_path).convert("RGB"))
                        is_body = TAG_BOM_BODY_ONLY in tags and TAG_BOM not in tags
                        fs_uris, fs_caps = _stage4b_fewshot_for_tags(tags)
                        if fs_uris:
                            notify(f"  {cid} 抽取 few-shot 提示图 {len(fs_uris)} 张")
                        prompt = build_table_grounded_vlm_prompt(
                            page_1,
                            total_pages,
                            ocr_lines,
                            meta,
                            tags=tags,
                            bom_header_hint=canonical_bom_headers if is_body else None,
                            use_dual_panel=use_dual,
                            crop_only=crop_only,
                            fewshot_captions=fs_caps,
                        )
                        extract_images = list(fs_uris) + [b64] if fs_uris else [b64]
                        parsed, vm, raw = _call_vlm_json(
                            vlm_demo,
                            b64=b64,
                            prompt=prompt,
                            api_base=api_base,
                            model_name=model_name,
                            api_token=api_token,
                            notify=notify,
                            timing_label=f"vlm_{cid}_table",
                            image_uris=extract_images,
                        )
                        filtered = filter_vlm_result_by_tags(parsed, tags, region="table")
                        enriched = finalize_vlm_result(
                            filtered, ocr_lines, page_w, page_h, crop_only=crop_only
                        )
                        entry["result"] = enriched
                        entry["structure_extract_mode"] = vlm_opts["structure_extract_mode"]
                        entry["use_dual_panel"] = use_dual
                        entry["vlm_image"] = vlm_opts["vlm_image"]
                        entry["metrics"] = {"tag": tag_vm, "extract": vm}
                        _write_json(stage4 / f"{cid}_result.json", enriched)
                        _write_text(stage4 / f"{cid}_vlm_raw.txt", raw)
                        # 主列抽出合法表头后供续列 prompt / 合并对齐使用
                        if not is_body:
                            for brow in enriched.get("bom") or []:
                                if isinstance(brow, dict):
                                    keys = _bom_business_keys(brow)
                                    if keys and _keys_look_like_bom_headers(keys):
                                        canonical_bom_headers = keys
                                        break
                        crop_sec = round(time.perf_counter() - crop_t0, 3)
                        extract_crop_secs[cid] = crop_sec
                        notify(
                            f"  {cid} 抽取 {tags} 完成"
                            f"（{crop_sec:.3f}s, vlm={vlm_opts['vlm_image']}）"
                        )
                else:
                    entry["tags"] = [TAG_OTHER]
                    entry["skipped"] = True
                    extract_crop_secs[cid] = round(time.perf_counter() - crop_t0, 3)
                    notify(f"  {cid} 未知 region_type={region}，跳过")

            except Exception as e:
                entry["error"] = str(e)
                entry["result"] = {}
                raw_out = getattr(e, "raw_output", "") or ""
                _write_text(stage4 / f"{cid}_vlm_raw.txt", raw_out)
                extract_crop_secs[cid] = round(time.perf_counter() - crop_t0, 3)
                notify(f"  {cid} VLM 失败（{extract_crop_secs[cid]:.3f}s）: {e}")
            meta["tags"] = list(entry.get("tags") or tags)
            meta["ocr_skipped"] = bool((ocr_payloads.get(cid) or {}).get("skipped"))
            meta["extract_skipped"] = bool(entry.get("skipped"))
            if "structure_extract_mode" in entry:
                meta["structure_extract_mode"] = entry["structure_extract_mode"]
            if "use_dual_panel" in entry:
                meta["use_dual_panel"] = entry["use_dual_panel"]
                meta["vlm_image"] = entry.get("vlm_image")
            _write_json(stage2 / f"{cid}_meta.json", meta)
            vlm_results.append(entry)
        _mark_stage(
            "vlm_extract",
            {
                "by_crop_sec": extract_crop_secs,
                "task_count": len(vlm_results),
                "tag_stats": tag_stats,
            },
        )
    elif skip_vlm:
        notify("Stage4 VLM 已跳过 (--skip-vlm)")
        for meta in crop_metas:
            cid = meta["crop_id"]
            meta["tags"] = list(tags_by_crop.get(cid) or [])
            meta["ocr_skipped"] = bool((ocr_payloads.get(cid) or {}).get("skipped"))

    # final：跨裁片追加整合（不改上游 result）；再按 ocr_line_indices 回写页坐标
    final_dir = page_dir / "final"
    final_dir.mkdir(parents=True, exist_ok=True)
    merged = merge_page_results(vlm_results)
    merged["page"] = page_1
    merged["page_size"] = {"width": page_w, "height": page_h}
    merged["crop_count"] = len(crop_metas)
    if not ocr_payloads and stage3.is_dir():
        for json_f in stage3.glob("*_ocr.json"):
            cid = json_f.stem.replace("_ocr", "")
            try:
                ocr_payloads[cid] = json.loads(json_f.read_text(encoding="utf-8"))
            except Exception:
                pass
    all_ocr_lines: List[Dict[str, Any]] = []
    for _cid, payload in (ocr_payloads or {}).items():
        if isinstance(payload, dict):
            for ln in payload.get("lines") or []:
                if isinstance(ln, dict):
                    all_ocr_lines.append(ln)
    expand_bom_dan_zong_zhong_from_ocr(merged.get("bom"), all_ocr_lines)
    shrink_bom_dan_zong_zhong_without_ocr(merged.get("bom"), all_ocr_lines)
    reorder_bom_remark_after_weight(merged.get("bom"))
    recompute_merged_boxes_from_ocr_data(merged, ocr_payloads)
    expand_merged_bom_boxes_x_to_crop(merged, crop_metas)
    from text_extract_service.pipeline.title_block_gb_key_infer import (
        apply_gb_key_infer_to_merged,
    )

    apply_gb_key_infer_to_merged(merged, ocr_data_by_crop=ocr_payloads)
    _write_json(final_dir / "merged.json", merged)

    page_sec = round(time.perf_counter() - page_t0, 3)
    metrics["page_sec"] = page_sec
    stage_secs = {
        k: (v.get("sec") if isinstance(v, dict) else None)
        for k, v in (metrics.get("stages") or {}).items()
    }
    summary = f"本页总耗时 {page_sec:.3f}s · 分阶段 {stage_secs}"
    _log(f"[阶段计时] {summary}")
    notify(summary)
    _write_json(final_dir / "metrics.json", metrics)

    return {"metrics": metrics, "merged": merged, "crop_metas": crop_metas, "vlm_results": vlm_results}


def build_arg_parser() -> argparse.ArgumentParser:
    """构建 Layout→OCR→VLM 流水线 CLI 参数解析器。

    Returns:
        已配置好常用参数（input/output/pages/weights/skip-*）的 ArgumentParser。
    """
    p = argparse.ArgumentParser(description="Layout → OCR → VLM 工程图结构化 Pipeline")
    p.add_argument("input", nargs="?", default=None, help="PDF/图像/目录，默认 DEFAULT_INPUT_PATH")
    p.add_argument("-o", "--output", default=None, help=f"输出根目录，默认 {DEFAULT_OUTPUT_DIR}")
    p.add_argument("--pages", default=None, help="PDF 页码 1-based，如 1,3-5")
    p.add_argument("--weights", default=LAYOUT_WEIGHTS, help="RT-DETR 权重")
    p.add_argument("--dpi", type=int, default=RASTER_DPI)
    p.add_argument("--conf", type=float, default=LAYOUT_CONF)
    p.add_argument("--skip-vlm", action="store_true", help="仅跑 layout + OCR，不调 VLM")
    p.add_argument("--skip-layout", action="store_true", help="跳过版面检测（需已有 stage1 产物）")
    p.add_argument("--skip-ocr", action="store_true", help="跳过 OCR")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    """CLI 入口：收集页源 → 加载模型 → 逐页 ``process_one_page``。

    Args:
        argv: 命令行参数列表；None 时使用 ``sys.argv[1:]``。

    Returns:
        进程退出码：0 成功；1 输入无效；2 VLM token 等配置失败。
    """
    global RUN_LAYOUT, RUN_OCR, RUN_VLM

    args = build_arg_parser().parse_args(argv)
    raw_in = (args.input or DEFAULT_INPUT_PATH or "").strip()
    if not raw_in:
        print("请指定输入或在脚本顶部设置 DEFAULT_INPUT_PATH。", file=sys.stderr)
        return 1
    if not args.input:
        _log(f"使用 DEFAULT_INPUT_PATH: {raw_in}")

    RUN_LAYOUT = not args.skip_layout
    RUN_OCR = not args.skip_ocr
    RUN_VLM = not args.skip_vlm

    try:
        sources = collect_raster_page_sources(raw_in, args.pages)
    except (FileNotFoundError, ValueError) as e:
        print(str(e), file=sys.stderr)
        return 1
    if not sources:
        print("未找到可处理的 PDF/图像。", file=sys.stderr)
        return 1

    weights = Path(args.weights).expanduser()

    vlm_demo: Optional[Any] = None
    skip_vlm = args.skip_vlm
    api_base = ""
    model_name = ""
    api_token = ""
    if RUN_VLM and not skip_vlm:
        vlm_demo = _load_vlm_demo()
        if vlm_demo._vlm_backend() == "ollama":
            api_base = vlm_demo._default_ollama_host()
            model_name = vlm_demo._ollama_model_name()
        else:
            api_base = vlm_demo._default_api_base()
            model_name = vlm_demo._default_model()
            try:
                api_token = vlm_demo._resolve_api_token()
            except SystemExit as e:
                print(str(e), file=sys.stderr)
                return 2

    out_root = Path(args.output or DEFAULT_OUTPUT_DIR).expanduser().resolve()
    job_stem = _sanitize_dir_name(job_dir_basename_from_input(raw_in))
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    job_dir = out_root / f"{job_stem}_{stamp}"
    job_dir.mkdir(parents=True, exist_ok=True)

    run_meta = {
        "input": os.path.abspath(os.path.expanduser(raw_in)),
        "job_dir": str(job_dir),
        "dpi": args.dpi,
        "layout_weights": str(weights),
        "vlm_backend": (vlm_demo._vlm_backend() if vlm_demo is not None else VLM_BACKEND if not skip_vlm else None),
        "skip_vlm": skip_vlm,
        "item_count": len(sources),
    }
    _write_json(job_dir / "run_meta.json", run_meta)

    layout_model = None
    ocr_engine = create_paddleocr_engine() if RUN_OCR else None
    from pipeline_shared.ai_model_client import default_layout_api

    layout_api = default_layout_api() if RUN_LAYOUT else None

    _log(f"输出: {job_dir} | 共 {len(sources)} 页 | VLM={'关' if skip_vlm or not RUN_VLM else '开'}")

    for seq, src in enumerate(sources, start=1):
        seg = output_item_dir_name(seq, src)
        page_dir = job_dir / seg
        page_dir.mkdir(parents=True, exist_ok=True)
        _log(f"--- [{seq}/{len(sources)}] {src.label()} ---")

        def cb(msg: str, _lbl: str = src.label()) -> None:
            _log(f"  [{_lbl}] {msg}")

        summary = process_one_page(
            src,
            page_dir,
            layout_model,
            ocr_engine,
            vlm_demo,
            api_base,
            model_name,
            api_token,
            dpi=args.dpi,
            skip_vlm=skip_vlm,
            status_callback=cb,
            layout_api=layout_api,
        )
        _write_json(page_dir / "page_summary.json", summary)
        _log(f"  完成 → {page_dir / 'final' / 'merged.json'}")

    _log("Pipeline 全部完成。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
