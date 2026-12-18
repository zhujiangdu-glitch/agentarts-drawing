#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
RT-DETR 版面检测：批量推理 + JSON + 可视化。

输入：单个 PDF、单个图像、或目录（顶层 .pdf / 常见图像扩展名，可混合）。
输出：每个处理单元一个子目录，含 page.png、detections.json、layout_vis.png。

用法：
  # 未传参时使用脚本顶部 DEFAULT_INPUT_PATH
  python batch_predict_vis.py
  python batch_predict_vis.py ./drawing.pdf
  python batch_predict_vis.py ./images_dir -o ./out --pages 1,3-5
  python batch_predict_vis.py ./page.png --weights /path/to/model.pt --conf 0.5 --dpi 150
  # 未传 --weights 时默认 model_weights/registry.yaml → layout_rtdetr
"""

from __future__ import annotations

import argparse
import colorsys
import json
import os
import re
import sys
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import fitz  # PyMuPDF
from PIL import Image, ImageDraw, ImageFont
from ultralytics import RTDETR

_SCRIPT_DIR = Path(__file__).resolve().parent
_PIPELINE_ALL = _SCRIPT_DIR.parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))


def _default_weights() -> Optional[Path]:
    from pipeline_shared.model_registry import try_resolve_model_weights

    return try_resolve_model_weights("layout_rtdetr")


DEFAULT_WEIGHTS = _default_weights()
DEFAULT_OUTPUT_DIR = _SCRIPT_DIR / "layout_dec_batch_output"

# 可直接填写：待解析的 PDF / 图像 / 目录；命令行参数优先。
DEFAULT_INPUT_PATH: str = str(_SCRIPT_DIR.parent / "data_test")

IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"})

# 类别可视化配色（RGB）；未知类名按 hash 取色
CLASS_COLORS: Dict[str, Tuple[int, int, int]] = {
    "drawing": (46, 134, 222),
    "note": (255, 140, 0),
    "table": (220, 53, 69),
    "title_block": (220, 53, 69),
    "bom": (155, 89, 182),
}

FONT_CANDIDATES = (
    str(_SCRIPT_DIR.parent / "fonts" / "NotoSansCJKsc-Regular.otf"),
    str(_SCRIPT_DIR.parent / "fonts" / "NotoSansSC-Regular.otf"),
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
)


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


def _log(msg: str) -> None:
    print(msg, flush=True)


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
        indices = _parse_pages_arg(pages_arg, total)
        for i in indices:
            out.append(RasterPageSource(path=pdf_path, page_index_0=i, total_pages=total, is_pdf=True))

    if os.path.isfile(ap):
        if _is_pdf_path(ap):
            add_pdf_pages(ap)
        elif _is_image_path(ap):
            if pages_arg and str(pages_arg).strip():
                _log("提示：输入为单张图像，已忽略 --pages。")
            out.append(RasterPageSource(path=ap, page_index_0=0, total_pages=1, is_pdf=False))
        else:
            raise ValueError(f"不支持的文件类型: {ap}（仅支持 .pdf 或图像 {sorted(IMAGE_EXTENSIONS)}）")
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
            else:
                _log(f"跳过（非 PDF/图像）: {name}")
        return out

    raise ValueError(f"不是文件或目录: {ap}")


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


def render_source_to_pil(src: RasterPageSource, dpi: int) -> Image.Image:
    if src.is_pdf:
        doc = fitz.open(src.path)
        try:
            if src.page_index_0 < 0 or src.page_index_0 >= len(doc):
                raise ValueError(f"页码越界: {src.page_1based}（共 {len(doc)} 页）")
            pix = doc[src.page_index_0].get_pixmap(dpi=dpi)
            return Image.open(BytesIO(pix.tobytes("png"))).convert("RGB")
        finally:
            doc.close()

    doc = fitz.open(src.path)
    try:
        if len(doc) < 1:
            raise ValueError(f"无法作为图像打开: {src.path}")
        pix = doc[0].get_pixmap(dpi=dpi)
        return Image.open(BytesIO(pix.tobytes("png"))).convert("RGB")
    finally:
        doc.close()


def _resolve_font(size: int = 16) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for fp in FONT_CANDIDATES:
        if os.path.isfile(fp):
            try:
                return ImageFont.truetype(fp, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _color_for_class(class_name: str) -> Tuple[int, int, int]:
    if class_name in CLASS_COLORS:
        return CLASS_COLORS[class_name]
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


def draw_layout_vis(
    image: Image.Image,
    detections: List[Dict[str, Any]],
    line_width: int = 3,
) -> Image.Image:
    vis = image.copy()
    draw = ImageDraw.Draw(vis)
    font = _resolve_font(16)
    small_font = _resolve_font(13)

    # 置信度高的框后画，避免被完全遮挡
    ordered = sorted(detections, key=lambda d: float(d.get("confidence") or 0))

    for det in ordered:
        x1, y1, x2, y2 = [float(v) for v in det["xyxy"]]
        class_name = str(det.get("class_name") or "?")
        conf = float(det.get("confidence") or 0)
        color = _color_for_class(class_name)

        draw.rectangle([x1, y1, x2, y2], outline=color, width=line_width)

        label = f"{class_name} {conf:.2f}"
        text_bbox = draw.textbbox((0, 0), label, font=font)
        tw, th = text_bbox[2] - text_bbox[0], text_bbox[3] - text_bbox[1]
        pad = 2
        tx = max(0, min(x1, vis.width - tw - pad * 2))
        ty = max(0, y1 - th - pad * 2)
        if ty <= 0:
            ty = min(y1 + 2, vis.height - th - pad * 2)
        draw.rectangle([tx, ty, tx + tw + pad * 2, ty + th + pad * 2], fill=color)
        draw.text((tx + pad, ty + pad), label, fill=(255, 255, 255), font=font)

    # 图例
    legend_x, legend_y = 8, 8
    seen_classes = sorted({str(d.get("class_name") or "?") for d in detections})
    if seen_classes:
        legend_lines = ["图例:"] + [f"■ {name}" for name in seen_classes]
        line_h = 18
        box_h = 8 + len(legend_lines) * line_h + 4
        box_w = 160
        draw.rectangle([legend_x, legend_y, legend_x + box_w, legend_y + box_h], fill=(255, 255, 255, 200))
        draw.rectangle([legend_x, legend_y, legend_x + box_w, legend_y + box_h], outline=(80, 80, 80), width=1)
        for i, line in enumerate(legend_lines):
            y = legend_y + 6 + i * line_h
            if i == 0:
                draw.text((legend_x + 6, y), line, fill=(0, 0, 0), font=small_font)
            else:
                name = line[2:]
                c = _color_for_class(name)
                draw.rectangle([legend_x + 8, y + 3, legend_x + 20, y + 13], fill=c)
                draw.text((legend_x + 26, y), name, fill=(0, 0, 0), font=small_font)

    return vis


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="RT-DETR 版面检测：批量推理 + JSON + 可视化（支持 PDF/图像/目录）")
    p.add_argument(
        "input",
        nargs="?",
        default=None,
        help=f"输入路径：PDF、图像或目录（默认取脚本顶部 DEFAULT_INPUT_PATH: {DEFAULT_INPUT_PATH}）",
    )
    p.add_argument("-o", "--output", default=None, help=f"输出根目录（默认 {DEFAULT_OUTPUT_DIR}）")
    p.add_argument(
        "-w",
        "--weights",
        default=str(DEFAULT_WEIGHTS) if DEFAULT_WEIGHTS else "",
        help="RT-DETR 权重（本仓已无默认文件；请显式传入或到 ai-model-service 取）",
    )
    p.add_argument("--pages", default=None, help="仅处理 PDF 指定页（1-based），如 1,3-5")
    p.add_argument("--conf", type=float, default=0.5, help="置信度阈值，默认 0.5")
    p.add_argument("--imgsz", type=int, default=1280, help="推理输入边长，默认 1280")
    p.add_argument("--dpi", type=int, default=150, help="PDF/图像渲染 DPI，默认 150")
    p.add_argument("--no-save-page", action="store_true", help="不保存 page.png（仅保留 vis 与 json）")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_arg_parser().parse_args(argv)

    raw_in = (args.input or DEFAULT_INPUT_PATH or "").strip()
    if not raw_in:
        print(
            "请指定输入路径：命令行传入，或在脚本顶部设置 DEFAULT_INPUT_PATH。",
            file=sys.stderr,
        )
        return 1
    if not args.input:
        _log(f"未指定命令行输入，使用 DEFAULT_INPUT_PATH: {raw_in}")

    weights = Path(args.weights).expanduser()
    if not weights.is_file():
        print(f"权重文件不存在: {weights}", file=sys.stderr)
        return 2

    try:
        sources = collect_raster_page_sources(raw_in, args.pages)
    except (FileNotFoundError, ValueError) as e:
        print(str(e), file=sys.stderr)
        return 1

    if not sources:
        print("未找到可处理的 PDF 或图像。", file=sys.stderr)
        return 1

    out_root = Path(args.output or DEFAULT_OUTPUT_DIR).expanduser().resolve()
    job_stem = _sanitize_dir_name(job_dir_basename_from_input(raw_in))
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    job_dir = out_root / f"{job_stem}_{stamp}"
    job_dir.mkdir(parents=True, exist_ok=True)

    meta = {
        "input_path": os.path.abspath(os.path.expanduser(raw_in)),
        "weights": str(weights.resolve()),
        "conf": args.conf,
        "imgsz": args.imgsz,
        "dpi": args.dpi,
        "item_count": len(sources),
        "items": [
            {
                "path": s.path,
                "page_1based": s.page_1based,
                "total_pages": s.total_pages,
                "is_pdf": s.is_pdf,
            }
            for s in sources
        ],
        "job_dir": str(job_dir),
        "pages_filter": args.pages,
    }
    write_json(job_dir / "run_meta.json", meta)

    _log(f"加载模型: {weights}")
    model = RTDETR(str(weights))
    names = model.names if isinstance(model.names, dict) else dict(enumerate(model.names))

    summary_items: List[Dict[str, Any]] = []

    for seq, src in enumerate(sources, start=1):
        seg = output_item_dir_name(seq, src)
        page_dir = job_dir / seg
        page_dir.mkdir(parents=True, exist_ok=True)
        _log(f"--- [{seq}/{len(sources)}] {src.label()} ---")

        pil_img = render_source_to_pil(src, dpi=args.dpi)
        w, h = pil_img.size

        page_png = page_dir / "page.png"
        if not args.no_save_page:
            pil_img.save(page_png)

        # Ultralytics 对路径推理最稳；先写临时 page 供 predict 使用
        infer_path = page_png if not args.no_save_page else page_dir / "_infer_page.png"
        if args.no_save_page:
            pil_img.save(infer_path)

        result = model.predict(source=str(infer_path), imgsz=args.imgsz, conf=args.conf, verbose=False)[0]
        detections = detections_from_result(result, names)

        payload = {
            "source_path": os.path.abspath(src.path),
            "is_pdf": src.is_pdf,
            "page_1based": src.page_1based,
            "total_pages": src.total_pages,
            "render_dpi": args.dpi,
            "width": w,
            "height": h,
            "detection_count": len(detections),
            "detections": detections,
        }
        write_json(page_dir / "detections.json", payload)

        vis = draw_layout_vis(pil_img, detections)
        vis.save(page_dir / "layout_vis.png")

        if args.no_save_page and infer_path.name == "_infer_page.png":
            infer_path.unlink(missing_ok=True)

        summary_items.append(
            {
                "seq": seq,
                "label": src.label(),
                "output_dir": seg,
                "detection_count": len(detections),
                "classes": sorted({d["class_name"] for d in detections}),
            }
        )
        _log(f"  检出 {len(detections)} 框 → {page_dir / 'layout_vis.png'}")

    summary = {
        "job_dir": str(job_dir),
        "total_items": len(summary_items),
        "total_detections": sum(x["detection_count"] for x in summary_items),
        "items": summary_items,
    }
    write_json(job_dir / "summary.json", summary)

    _log(f"全部完成。输出目录: {job_dir}")
    _log(f"汇总: {job_dir / 'summary.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
