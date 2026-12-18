#!/usr/bin/env python3
"""PRT 表格裁切 + VLM 类型判断（标题栏 / 明细表 / 变更栏 / other）。

流程：
  1. 读取 Table.json，按 bbox 汇总每张表的外包框（PDF pt）
  2. 渲染 PDF 并裁切各表格区域为 PNG
  3. 将裁切图送 VLM 做类型判断

直接运行：python classify_prt_table_by_vlm.py
"""

from __future__ import annotations

import base64
import json
import os
import re
import sys
from io import BytesIO
from pathlib import Path

import requests
from PIL import Image

from visualize_prt_table_bbox import (
    INPUT_FOLDER,
    OUTPUT_DPI,
    MAX_OUTPUT_PIXELS,
    TABLE_JSON_GLOB,
    collect_table_json_files,
    find_pdf_for_json,
    load_table_json,
    render_page_image,
    render_scale_for_page,
    table_blocks,
    table_corner_bounds_pdf_pt,
)

# ── 输出目录 ────────────────────────────────────────────────────
CROP_DIR = INPUT_FOLDER / "_viz_out" / "table_crops"
RESULT_PATH = INPUT_FOLDER / "_viz_out" / "table_vlm_classify.json"

TABLE_TYPES = ("标题栏", "明细表", "变更栏", "other")

CLASSIFY_PROMPT = (
    "你是工程图纸表格分类助手。请根据这张表格区域截图判断表格类型。\n"
    "只能从以下类型中选一个：标题栏、明细表、变更栏、other。\n"
    "- 标题栏：含图纸编号、比例、图幅、材料、签署区等；\n"
    "- 明细表：含序号/件号/数量等 BOM 列表；\n"
    "- 变更栏：含版本、设变号、更改标记、更改描述等；\n"
    "- other：技术要求、工艺参数表、空表、无法辨认等。\n"
    '只返回 JSON：{"类型":"...", "置信度":0.0~1.0, "理由":"不超过40字"}'
)


def _vlm_config() -> tuple[str, str, str]:
    try:
        from text_extract_service.pipeline.vlm_runtime import get_vlm_endpoint

        api_base, model_name, token = get_vlm_endpoint()
        if api_base and model_name and token:
            return api_base, model_name, token
    except Exception:
        pass
    api_base = os.environ.get("VLM_API_BASE_URL", "http://ai.hoteamsoft.com:8801/v1").rstrip("/")
    model_name = os.environ.get("VLM_MODEL_NAME", "Qwen3.5-35B-A3B")
    raw_key = (
        os.environ.get("VLM_API_TOKEN")
        or os.environ.get("VLM_API_KEY")
        or "Bearer sk-wy16XoNFyYTWYMN8g0Pxwvi7R58uirdARYroXFBls3giq0GN"
    )
    token = raw_key if raw_key.lower().startswith("bearer ") else f"Bearer {raw_key}"
    return api_base, model_name, token


def image_to_data_uri(img: Image.Image) -> str:
    buf = BytesIO()
    img.save(buf, format="PNG")
    encoded = base64.b64encode(buf.getvalue()).decode("utf-8")
    return f"data:image/png;base64,{encoded}"


def crop_table_from_page(
    page_img: Image.Image,
    bounds: tuple[float, float, float, float],
    *,
    page_h: float,
    scale: float,
    padding_pt: float = 2.0,
) -> Image.Image:
    xmin, ymin, xmax, ymax = bounds
    xmin -= padding_pt
    ymin -= padding_pt
    xmax += padding_pt
    ymax += padding_pt

    left = max(0, int(xmin * scale))
    right = min(page_img.width, int(xmax * scale) + 1)
    top = max(0, int((page_h - ymax) * scale))
    bottom = min(page_img.height, int((page_h - ymin) * scale) + 1)
    if right <= left or bottom <= top:
        raise ValueError(f"无效裁切区域: {bounds}")
    return page_img.crop((left, top, right, bottom))


def parse_json_from_vlm(text: str) -> dict:
    text = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1).strip()
    return json.loads(text)


def _vlm_http_headers(token: str) -> dict:
    from text_extract_service.pipeline.vlm_runtime import vlm_http_headers

    return vlm_http_headers(token)


def call_vlm_classify(image_path: Path, *, timeout: int = 120) -> dict:
    api_base, model_name, token = _vlm_config()
    data_uri = image_to_data_uri(Image.open(image_path).convert("RGB"))
    resp = requests.post(
        f"{api_base}/chat/completions",
        headers=_vlm_http_headers(token),
        json={
            "model": model_name,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "text", "text": CLASSIFY_PROMPT},
                    {"type": "image_url", "image_url": {"url": data_uri}},
                ],
            }],
            "temperature": 0,
            "max_tokens": 256,
            "chat_template_kwargs": {"enable_thinking": False},
        },
        timeout=timeout,
    )
    if resp.status_code >= 400:
        import logging

        from pipeline_shared.model_log import log_model_http_error

        log_model_http_error(logging.getLogger(__name__), resp, kind="text_vlm", model=model_name)
    resp.raise_for_status()
    content = resp.json()["choices"][0]["message"]["content"]
    result = parse_json_from_vlm(content)
    table_type = result.get("类型", "other")
    if table_type not in TABLE_TYPES:
        table_type = "other"
    return {
        "table_type": table_type,
        "confidence": float(result.get("置信度", 0.7)),
        "reason": result.get("理由", ""),
        "raw_response": content,
    }


def process_one(pdf_path: Path, json_path: Path, crop_subdir: Path) -> dict:
    data = load_table_json(json_path)
    doc_info = __import__("fitz").open(pdf_path)
    try:
        page = doc_info[0]
        pw, ph = page.rect.width, page.rect.height
    finally:
        doc_info.close()

    raster_scale = render_scale_for_page(pw, ph)
    page_img, pw, ph, raster_scale = render_page_image(pdf_path, raster_scale)
    crop_subdir.mkdir(parents=True, exist_ok=True)

    tables_out: list[dict] = []
    for ti, block in enumerate(table_blocks(data)):
        bounds = table_corner_bounds_pdf_pt(block)
        if bounds is None:
            continue

        crop_name = f"{json_path.stem}_table{ti}.png"
        crop_path = crop_subdir / crop_name
        crop_img = crop_table_from_page(page_img, bounds, page_h=ph, scale=raster_scale)
        crop_img.save(crop_path)

        xmin, ymin, xmax, ymax = bounds
        entry = {
            "table_index": ti,
            "crop_path": str(crop_path),
            "pdf_rect": [xmin, ymin, xmax, ymax],
            "corners_pdf_pt": {
                "bottom_left": [xmin, ymin],
                "top_right": [xmax, ymax],
            },
        }

        try:
            vlm = call_vlm_classify(crop_path)
            entry.update({
                "table_type": vlm["table_type"],
                "confidence": vlm["confidence"],
                "reason": vlm["reason"],
                "method": "vlm",
            })
            print(
                f"     表格[{ti}] -> {vlm['table_type']} "
                f"({vlm['confidence']:.2f})  {crop_name}"
            )
        except Exception as e:
            entry.update({
                "table_type": "other",
                "confidence": 0.0,
                "reason": str(e),
                "method": "vlm_failed",
            })
            print(f"     表格[{ti}] VLM 失败: {e}", file=sys.stderr)

        tables_out.append(entry)

    return {
        "pdf": str(pdf_path),
        "json": str(json_path),
        "page_w": pw,
        "page_h": ph,
        "render_dpi_effective": round(raster_scale * 72, 1),
        "tables": tables_out,
    }


def main() -> None:
    folder = INPUT_FOLDER.resolve()
    crop_root = CROP_DIR.resolve()
    json_files = collect_table_json_files(folder)
    if not json_files:
        print(f"未在 {folder} 找到 {TABLE_JSON_GLOB}", file=sys.stderr)
        raise SystemExit(1)

    print(f"输入目录: {folder}")
    print(f"裁切输出: {crop_root}")
    print(f"VLM 模型: {_vlm_config()[1]}")
    print("-" * 60)

    results: list[dict] = []
    for jp in json_files:
        pdf = find_pdf_for_json(jp)
        if not pdf:
            print(f"[跳过] 无对应 PDF: {jp.name}")
            continue
        print(f"[处理] {jp.name}")
        subdir = crop_root / jp.stem
        try:
            results.append(process_one(pdf, jp, subdir))
        except Exception as e:
            print(f"[失败] {jp.name}: {e}", file=sys.stderr)

    RESULT_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULT_PATH.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print("-" * 60)
    print(f"完成: {len(results)} 份图纸，结果 -> {RESULT_PATH}")


if __name__ == "__main__":
    main()
