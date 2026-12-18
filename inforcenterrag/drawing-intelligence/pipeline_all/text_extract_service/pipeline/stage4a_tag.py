"""Stage4a table 打标共用入口（PDF / DWG / PRT）。

封装：``build_table_tag_vlm_prompt`` + few-shot + ``normalize_table_tags`` + postprocess。
"""

from __future__ import annotations

import base64
import re
from io import BytesIO
from pathlib import Path
from typing import Any, List, Optional

import requests
from PIL import Image

from pipeline_shared.text_table_core.postprocess import (
    reconcile_tags_with_reason,
    refine_tags_with_cell_hints,
)
from pipeline_shared.text_table_core.tags import normalize_table_tags
from text_extract_service.dwg_text.vlm_utils import parse_json_from_vlm
from text_extract_service.pipeline.layout_ocr_vlm_pipeline import build_table_tag_vlm_prompt
from text_extract_service.pipeline.table_tag_fewshot import load_table_tag_fewshot_images
from text_extract_service.pipeline.vlm_runtime import get_vlm_endpoint, get_vlm_timeout_sec, vlm_http_headers


def _image_to_data_uri(img: Image.Image) -> str:
    buf = BytesIO()
    img.save(buf, format="PNG")
    return f"data:image/png;base64,{base64.b64encode(buf.getvalue()).decode('utf-8')}"


def cells_text_as_ocr_lines(cells: list[dict] | None, *, limit: int = 80) -> List[dict[str, str]]:
    """CAD cells 文本摘要 → Stage4a prompt 的弱 OCR 行。"""
    lines: List[dict[str, str]] = []
    for cell in cells or []:
        t = re.sub(r"\s+", " ", str(cell.get("text") or "").strip())
        if not t:
            continue
        lines.append({"text": t})
        if len(lines) >= limit:
            break
    return lines


def call_stage4a_vlm(
    image_uris: list[str],
    prompt: str,
    *,
    timeout: int | None = None,
) -> dict[str, Any]:
    api_base, model_name, token = get_vlm_endpoint()
    if not api_base or not model_name or not token or token.strip().lower() in {"bearer", "bearer "}:
        raise RuntimeError("VLM 未配置（vlm.api_base_url / model / api_token）")
    content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    for uri in image_uris:
        content.append({"type": "image_url", "image_url": {"url": uri}})
    resp = requests.post(
        f"{api_base.rstrip('/')}/chat/completions",
        headers=vlm_http_headers(token),
        json={
            "model": model_name,
            "messages": [{"role": "user", "content": content}],
            "temperature": 0,
        },
        timeout=int(timeout if timeout is not None else get_vlm_timeout_sec()),
    )
    if resp.status_code >= 400:
        from pipeline_shared.model_log import log_model_http_error
        import logging

        log_model_http_error(logging.getLogger(__name__), resp, kind="text_vlm", model=model_name)
    resp.raise_for_status()
    raw_text = resp.json()["choices"][0]["message"]["content"]
    parsed = parse_json_from_vlm(raw_text)
    parsed["_raw_response"] = raw_text
    return parsed


def classify_table_crop_stage4a(
    crop_path: Path,
    *,
    cells: list[dict] | None = None,
    ocr_lines: list[dict] | None = None,
    page_1based: int = 1,
    total_pages: int = 1,
    crop_meta: Optional[dict[str, Any]] = None,
    use_fewshot: bool = True,
) -> dict[str, Any]:
    """对 table 裁片做 Stage4a 细标签打标。"""
    try:
        fewshot_uris: list[str] = []
        fewshot_caps: list[dict] = []
        if use_fewshot:
            fewshot_uris, fewshot_caps = load_table_tag_fewshot_images()
        crop_img = Image.open(crop_path).convert("RGB")
        crop_uri = _image_to_data_uri(crop_img)
        lines = ocr_lines if ocr_lines is not None else cells_text_as_ocr_lines(cells)
        prompt = build_table_tag_vlm_prompt(
            page_1based,
            total_pages,
            lines or None,
            crop_meta or {"cells_count": len(cells or [])},
            fewshot_captions=fewshot_caps,
        )
        tag_images = list(fewshot_uris) + [crop_uri] if fewshot_uris else [crop_uri]
        raw = call_stage4a_vlm(tag_images, prompt)
        reason = str(raw.get("理由") or raw.get("reason") or "")
        tags = normalize_table_tags(raw)
        tags = reconcile_tags_with_reason(tags, reason)
        tags = refine_tags_with_cell_hints(tags, cells, reason=reason)
        tags = normalize_table_tags(tags)
        return {
            "tags": tags,
            "confidence": float(raw.get("置信度", raw.get("confidence", 0.7))),
            "reason": reason,
            "method": "stage4a_vlm",
            "fewshot_n": len(fewshot_uris),
            "raw_response": raw.get("_raw_response", ""),
        }
    except Exception as exc:
        return {
            "tags": ["other"],
            "confidence": 0.0,
            "reason": str(exc),
            "method": "stage4a_vlm_failed",
            "fewshot_n": 0,
            "raw_response": "",
            "error": str(exc),
        }
