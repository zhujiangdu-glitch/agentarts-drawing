#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
工程图纸：标题栏、明细表(BOM)、变更栏、技术要求 四块区域的 VLM 结构化抽取（无 GUI）。

本目录实验版：支持整块 region 或单字段定位实验，并生成可视化 PNG。

实验模式 EXPERIMENT_MODE：
  "regions"                   — 标题栏 + 技术要求整块 region
  "field_drawing_size"        — 整页定位「图纸尺寸/图幅」字段
  "field_drawing_size_crop"        — 先裁标题栏，再在 crop 上定位图幅（含整页对比）
  "title_block_crop_three_regions" — 裁标题栏后，定位零件名称/图纸编号/图纸类型三块合并 region

依赖：PyMuPDF(fitz)、requests

配置：
  脚本顶部全局常量 VLM_BACKEND —— "openai" | "ollama"，选择 OpenAI 兼容接口或本地 Ollama（勿用 export）。
  其余多为环境变量：
  VLM_API_BASE_URL     OpenAI 兼容根路径，默认 http://ai.hoteamsoft.com:8801/v1
  VLM_API_TOKEN        openai 模式下必填（Bearer 或 sk-...）
  VLM_MODEL_NAME       默认 Qwen3.6-35B-A3B
  OLLAMA_HOST          ollama 模式，默认 http://localhost:11434
  OLLAMA_MODEL         ollama 模型名（未设置时回退到 VLM_MODEL_NAME）。是否支持图像以官方库标签为准：
                       https://ollama.com/library/<模型名>/tags 的 **Input** 列（如 qwen3.6:27b 为 Text, Image）。
                       同系列中带 *coding*、*-mlx* 等后缀的变体常为 **Text** only。子任务失败请看控制台「子任务失败」或该页 metrics.txt。
  脚本顶部 OLLAMA_THINK_ENABLED —— 对应 Ollama /api/chat 顶层字段 think（与官方 Python 示例 chat(..., think=True) 一致）；
  think=True 时模型可把推理放进 message.thinking、答案在 message.content；think=False 应在支持时关闭思考链。
  qwen3-vl 等部分模型可能仍长流 thinking 或忽略该开关，可换 instruct 变体或升级 Ollama。
  VLM_OUTPUT_DIR       输出根目录
  VLM_EXTRACT_VERBOSE  设为 0 可减少控制台输出；为 1（默认）时打印 [计时:openai|ollama] 流式诊断行
  脚本顶部四个布尔开关（为 True 才跑对应 VLM，否则跳过，仍写出该块的占位结果与空 raw）：
    EXTRACT_TITLE_BLOCK、EXTRACT_BOM、EXTRACT_REVISIONS、EXTRACT_TECHNICAL_REQUIREMENTS
  实验模式 EXPERIMENT_MODE：
    "regions"            — 标题栏 + 技术要求整块 region
    "field_drawing_size" — 整页定位「图纸尺寸/图幅」字段 box
    "field_drawing_size_crop" — 先 title_block_region 裁剪，再在 crop 上定位图幅
    "title_block_crop_three_regions" — 裁标题栏后定位零件名称/图纸编号/图纸类型三块合并 region
  title_block_crop_three_regions 输出：title_block_crop.png、title_block_three_regions_on_crop_vis.png

用法：
  # 在代码中设 VLM_BACKEND = "openai" 后：
  export VLM_API_TOKEN='Bearer sk-xxxx'
  python 107vlm_提取文本区域.py /path/to/drawing.pdf
  # 在代码中设 VLM_BACKEND = "ollama" 后：
  python 107vlm_提取文本区域.py ./page.png
  python 107vlm_提取文本区域.py ./images_folder -o ./out --pages 1,3-5

输入可为：单个 PDF、单个图像文件、或目录（顶层仅处理 .pdf 与常见图像扩展名；可混合）。
若未传命令行路径，则使用下方 DEFAULT_INPUT_PATH（可留空则必须传参）。
"""

from __future__ import annotations

import argparse
import base64
import json
import logging
import os
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

import fitz  # PyMuPDF
import requests

# 可直接填写：输入路径（单个 PDF、单个图像，或包含 PDF/图像的文件夹顶层）；命令行参数优先。
# DEFAULT_INPUT_PATH: str = "data_train"
DEFAULT_INPUT_PATH: str = "./data_test"

# 推理后端：仅在此二选一修改，勿用 export VLM_BACKEND。
# "openai" — OpenAI 兼容接口（需 VLM_API_TOKEN）； "ollama" — 本地 Ollama /api/chat。
VLM_BACKEND: str = "openai"
# VLM_BACKEND: str = "ollama"

# Ollama：是否在 /api/chat 中开启「思考链」(think)。为 False 时传 "think": false，可明显缩短
# 「首字」前等待（你当前日志里 title_block 约 85s 主要在 message.thinking 流里）。
# 注意：qwen3-vl 部分标签可能仍忽略该参数（见 ollama issue）；若无效请换非思考变体如 *-instruct。
OLLAMA_THINK_ENABLED: bool = False

# 实验模式："regions" | "field_drawing_size" | "field_drawing_size_crop" | "title_block_crop_three_regions"
EXPERIMENT_MODE: str = "title_block_crop_three_regions"

# 标题栏 crop 上三块合并 region 的可视化配色 (key, 显示名, RGB)
TITLE_BLOCK_THREE_REGION_VIS: Tuple[Tuple[str, str, Tuple[float, float, float]], ...] = (
    ("part_name_region", "零件名称", (0.15, 0.35, 0.95)),
    ("drawing_number_region", "图纸编号", (1.0, 0.55, 0.0)),
    ("drawing_type_region", "图纸类型", (0.55, 0.15, 0.85)),
)

# 裁剪标题栏时的像素 padding（避免贴边裁切掉边框线）
TITLE_BLOCK_CROP_PAD_PX: int = 8

# 以下四项为 True 时才调用对应 VLM（EXPERIMENT_MODE="regions" 时生效）。
EXTRACT_TITLE_BLOCK: bool = True
EXTRACT_BOM: bool = False
EXTRACT_REVISIONS: bool = False
EXTRACT_TECHNICAL_REQUIREMENTS: bool = True

# regions 模式：仅输出整块 region（0–1000 归一化）。
WITH_REGION_BOX: bool = True
SAVE_BOX_VISUALIZATION: bool = True
TITLE_BLOCK_RASTER_DPI: int = 200

# ---------------------------------------------------------------------------
# 配置（环境变量优先）
# ---------------------------------------------------------------------------
def _default_api_base() -> str:
    return os.environ.get("VLM_API_BASE_URL", "http://ai.hoteamsoft.com:8801/v1").rstrip("/")


def _default_model() -> str:
    return os.environ.get("VLM_MODEL_NAME", "Qwen3.6-35B-A3B")


def _default_output_dir() -> str:
    return os.environ.get("VLM_OUTPUT_DIR", os.path.join(os.getcwd(), "vlm_drawing_regions_output"))


def _vlm_backend() -> str:
    """openai：OpenAI 兼容 /chat/completions；ollama：本地 Ollama /api/chat。取值来自脚本顶部全局常量 VLM_BACKEND。"""
    raw = (VLM_BACKEND or "openai").strip().lower()
    if raw in ("ollama", "local", "ollama_chat"):
        return "ollama"
    return "openai"


def _default_ollama_host() -> str:
    return os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")


def _ollama_model_name() -> str:
    return (os.environ.get("OLLAMA_MODEL") or os.environ.get("VLM_MODEL_NAME") or "qwen3-vl:30b-a3b-instruct").strip()


def _openai_auth_headers(token: str) -> dict:
    """direct 补 Bearer；proxy 按 VLM_API_KEY_HEADER 发送密钥本身。"""
    try:
        from pipeline_shared.openai_provider import authorization_headers
    except ImportError:
        tok = (token or "").strip()
        if tok and not tok.lower().startswith("bearer "):
            tok = f"Bearer {tok}"
        return {"Authorization": tok} if tok else {}
    return authorization_headers(
        token,
        os.getenv("VLM_ACCESS", "direct"),
        os.getenv("VLM_API_KEY_HEADER", "Authorization"),
    )


def _resolve_api_token() -> str:
    raw = (os.environ.get("VLM_API_TOKEN") or "").strip()
    if not raw:
        raise SystemExit(
            "当前为 OpenAI 兼容后端（脚本顶部 VLM_BACKEND=\"openai\"）：请设置环境变量 VLM_API_TOKEN（Bearer sk-... 或 sk-...）。\n"
            "若使用本地 Ollama，请将脚本顶部 VLM_BACKEND 改为 \"ollama\"，此时可不填 VLM_API_TOKEN。"
        )
    if raw.lower().startswith("bearer "):
        return raw
    return f"Bearer {raw}"


def _log_text_vlm_error(url: str, model: str, exc: BaseException, detail: str = "") -> None:
    try:
        from pipeline_shared.model_log import log_model_error, log_model_http_error
    except ImportError:
        return
    response = getattr(exc, "response", None)
    if response is not None and not detail:
        log_model_http_error(logging.getLogger(__name__), response, kind="text_vlm", model=model)
        return
    log_model_error(
        logging.getLogger(__name__),
        kind="text_vlm",
        url=url,
        model=model,
        detail=detail or str(exc),
    )


def _log(msg: str) -> None:
    if os.environ.get("VLM_EXTRACT_VERBOSE", "1").strip().lower() not in ("0", "false", "no", ""):
        print(msg, flush=True)


def _stream_timing_log(
    backend: str,
    label: str,
    t0: float,
    first_line_t: Optional[float],
    first_content_t: Optional[float],
    t_stream_end: float,
    chunk_or_line_count: int,
    out_chars: int,
    prompt_chars: int,
    extra: str = "",
) -> None:
    """详细计时写入控制台（受 VLM_EXTRACT_VERBOSE 控制）。"""
    fl = (first_line_t - t0) if first_line_t is not None else None
    fc = (first_content_t - t0) if first_content_t is not None else None
    tw = t_stream_end - t0
    fl_s = f"{fl:.3f}s" if fl is not None else "无"
    fc_s = f"{fc:.3f}s" if fc is not None else "未出现"
    _log(
        f"[计时:{backend}] {label} | prompt≈{prompt_chars}字 | 首流式行={fl_s} | 首段content={fc_s} | "
        f"流式墙钟={tw:.3f}s | 行/块数≈{chunk_or_line_count} | 输出{out_chars}字{extra}"
    )


# 目录扫描时识别的图像扩展名（小写比较）
IMAGE_EXTENSIONS = frozenset(
    {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
)


@dataclass(frozen=True)
class RasterPageSource:
    """一页待送 VLM 的光栅来源：来自 PDF 的某一页，或来自单个图像文件（视作 1/1 页）。"""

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


@dataclass(frozen=True)
class RasterPageImage:
    """送 VLM 的单页光栅图（PNG 字节 + 像素尺寸）。"""

    png_bytes: bytes
    width: int
    height: int

    @property
    def base64_uri(self) -> str:
        b64 = base64.b64encode(self.png_bytes).decode("utf-8")
        return f"data:image/png;base64,{b64}"


def _is_pdf_path(path: str) -> bool:
    return path.lower().endswith(".pdf")


def _is_image_path(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in IMAGE_EXTENSIONS


def _sanitize_dir_name(name: str, max_len: int = 80) -> str:
    s = re.sub(r"[^\w\-.]+", "_", name, flags=re.UNICODE).strip("._")
    return (s or "item")[:max_len]


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------
def pdf_get_page_count(pdf_path: str) -> int:
    doc = fitz.open(pdf_path)
    try:
        return len(doc)
    finally:
        doc.close()


def pdf_page_to_raster(
    pdf_path: str,
    page_index_0: int,
    dpi: int = TITLE_BLOCK_RASTER_DPI,
    status_callback: Optional[Callable[[str], None]] = None,
) -> RasterPageImage:
    """将 PDF 单页渲染为 PNG 字节及像素尺寸。"""
    doc = fitz.open(pdf_path)
    try:
        n = len(doc)
        if page_index_0 < 0 or page_index_0 >= n:
            raise ValueError(f"页码越界: {page_index_0 + 1}（共 {n} 页）")
        if status_callback:
            status_callback(f"正在渲染第 {page_index_0 + 1}/{n} 页图像（{dpi} DPI）...")
        page = doc[page_index_0]
        pix = page.get_pixmap(dpi=dpi)
        return RasterPageImage(
            png_bytes=pix.tobytes("png"),
            width=pix.width,
            height=pix.height,
        )
    finally:
        doc.close()


def pdf_page_to_base64(
    pdf_path: str, page_index_0: int, status_callback: Optional[Callable[[str], None]] = None
) -> str:
    """将 PDF 单页渲染为 data:image/png;base64,..."""
    return pdf_page_to_raster(
        pdf_path, page_index_0, dpi=TITLE_BLOCK_RASTER_DPI, status_callback=status_callback
    ).base64_uri


def raster_image_file_to_raster(
    image_path: str,
    dpi: int = TITLE_BLOCK_RASTER_DPI,
    status_callback: Optional[Callable[[str], None]] = None,
) -> RasterPageImage:
    """将单张图像文件渲染为 PNG 字节（PyMuPDF 将图像当作单页文档打开）。"""
    if status_callback:
        status_callback(f"正在载入图像: {os.path.basename(image_path)}（{dpi} DPI）…")
    doc = fitz.open(image_path)
    try:
        if len(doc) < 1:
            raise ValueError(f"无法作为图像打开: {image_path}")
        page = doc[0]
        pix = page.get_pixmap(dpi=dpi)
        return RasterPageImage(
            png_bytes=pix.tobytes("png"),
            width=pix.width,
            height=pix.height,
        )
    finally:
        doc.close()


def raster_image_file_to_base64(
    image_path: str, status_callback: Optional[Callable[[str], None]] = None
) -> str:
    """将单张图像文件渲染为 data:image/png;base64,..."""
    return raster_image_file_to_raster(
        image_path, dpi=TITLE_BLOCK_RASTER_DPI, status_callback=status_callback
    ).base64_uri


def source_page_to_raster(
    src: RasterPageSource,
    dpi: int = TITLE_BLOCK_RASTER_DPI,
    status_callback: Optional[Callable[[str], None]] = None,
) -> RasterPageImage:
    if src.is_pdf:
        return pdf_page_to_raster(src.path, src.page_index_0, dpi=dpi, status_callback=status_callback)
    if src.page_index_0 != 0:
        raise ValueError("图像文件仅支持单页，page_index_0 必须为 0")
    return raster_image_file_to_raster(src.path, dpi=dpi, status_callback=status_callback)


def source_page_to_base64(
    src: RasterPageSource, status_callback: Optional[Callable[[str], None]] = None
) -> str:
    return source_page_to_raster(src, status_callback=status_callback).base64_uri


# ---------------------------------------------------------------------------
# Prompt（泛化 JSON 输出；每任务仅输出一个 JSON 对象，无 Markdown 围栏、无解释文字）
# ---------------------------------------------------------------------------
def _page_scope_prefix(page_1based: int, total_pages: int) -> str:
    return (
        f"当前为第 {page_1based}/{total_pages} 页（仅此一页图纸，严禁臆造、严禁从其他页推断）。\n\n"
    )


def build_title_block_json_prompt(
    page_1based: int, total_pages: int, with_region: Optional[bool] = None
) -> str:
    with_region = WITH_REGION_BOX if with_region is None else with_region
    base = _page_scope_prefix(page_1based, total_pages) + (
        "角色定义：\n"
        "你是一位精通标准的资深机械工程图纸专家，具备强大的视觉空间推理和工程常识。\n"
        "任务目标：\n"
        "请识别本页图纸中**整块标题栏**（不仅限于右下角小网格），包含：签署/审核区、图纸名称区、比例图幅页码等参数区、"
        "密级与内部编号、底部法律声明/版权声明等，全部转为结构化 JSON。\n"
        "提取规则：\n"
        "1. 分区扫描（禁止漏块）：\n"
        "  - **签署与审核**：凡出现「审定/审核/校核/设计」及英文 Approved by、Reviewed by、Checked by、Designed by 等行，"
        "每行输出一条：label 为该行职务标签（含双语则**整段保留**，如「设 计 / Designed by」），value 为签名、姓名、日期等可读内容的合并字符串；"
        "若仅有标签无签名，value 用 null。\n"
        "  - **名称与图号区**：中间或上方大格内的图名、组件名、代号等，凡有独立格或独立印刷文字均逐条输出，勿合并丢失。\n"
        "  - **参数网格**：比例、图幅、页码/总页数、质量、密级、内部编号等；**页码类**若印刷为「第 1 页共 1 页 / Page 1 of 1」形式，"
        "label 与 value 均**忠实于图上文字**：仅英文则全英文，仅中文则全中文，中英并列则**整段保留**，**不得只取一半**。\n"
        "  - **底部声明**：法律声明、版权声明等中英对照长文本，作为一条或多条记录，label 用图上标题或「法律声明/Disclaimer」，"
        "value 为图上**实际语言内容**（可中英并列全文；保留换行可合并为空格）。\n"
        "2. 语言（禁止擅自翻译）：label、value 均**与图上印刷一致**——"
        "**若属性名或取值仅为英文，则保留英文，不要译成中文**；仅为中文则保留中文；中英并列则全部写入同一字符串（可用「 / 」连接）。\n"
        "3. 完整性（禁止漏项）：凡网格中已印刷或可读的**属性名称**，无论取值是否为空、为「/」「N/A」「无」，均须输出；无取值时 \"value\" 为 JSON null 或图中实际符号的字符串（与图一致即可）。\n"
        "4. 显式配对与 is_inferred：label、value 均为图上直接读出且配对无疑义 → \"is_inferred\": false；"
        "任一侧（label 或 value）依赖布局/常识补全 → \"is_inferred\": true；**禁止**在 label 明显为推理时仍写 false。\n"
    )
    if with_region:
        base += (
            "5. 整块区域坐标（相对整页图像，归一化 0–1000）：\n"
            "  - 坐标系：原点左上角 (0,0)，x 向右增大，y 向下增大。\n"
            "  - 格式：[x_min, y_min, x_max, y_max]，均为 0–1000 数值，且 x_min < x_max、y_min < y_max。\n"
            "  - 顶层必须输出 \"title_block_region\"：整块标题栏（含签署区、参数网格、变更记录区、声明等）的**外接矩形**；若无标题栏则为 null。\n"
            "  - **禁止**为每条 title_block 记录输出 box、cell_box 或任何逐行/逐字段坐标。\n"
            "6. 输出约束：严禁解释性文字或 Markdown，仅返回一个 JSON 对象。\n"
            "JSON 结构示例：\n"
            '{"title_block_region":[483,802,952,976],'
            '"title_block":[{"label":"Scale","value":"1:5","is_inferred":false},{"label":"材料 / MATERIAL","value":"45","is_inferred":false}]}\n'
            "若无标题栏，输出：{\"title_block_region\":null,\"title_block\":[]}"
        )
    else:
        base += (
            "5. 输出约束：严禁解释性文字或 Markdown，仅返回一个 JSON 对象。\n"
            "JSON 结构（必须严格包含顶层键 title_block，值为数组）：\n"
            '{"title_block":[{"label":"Scale","value":"1:5","is_inferred":false},{"label":"材料 / MATERIAL","value":"45","is_inferred":false}]}\n'
            "若无标题栏，输出：{\"title_block\":[]}"
        )
    return base


def build_drawing_size_field_prompt(
    page_1based: int,
    total_pages: int,
    coordinate_scope: str = "page",
) -> str:
    """标题栏「图纸尺寸 / 图幅」单字段定位。coordinate_scope: page | crop。"""
    if coordinate_scope == "crop":
        scope_text = (
            "当前输入图像为**已从整页裁下的标题栏区域**（仅此一块，无主视图/技术要求等其它内容）。\n"
            "坐标规则（相对**当前裁剪图**，归一化 0–1000）：\n"
        )
        task_loc = "在本**裁剪后的标题栏图像**中"
        forbid = "4. **禁止**输出裁剪图以外区域（当前图即全部可见范围）。\n"
    else:
        scope_text = (
            "坐标规则（相对**整页图像**，归一化 0–1000）：\n"
        )
        task_loc = "在本页图纸**标题栏**中"
        forbid = "4. **禁止**编造坐标；**禁止**输出标题栏以外区域。\n"

    return _page_scope_prefix(page_1based, total_pages) + (
        "角色定义：\n"
        "你是一位精通机械制图标准的工程图识别专家，擅长在标题栏中精确定位单个属性字段。\n"
        "任务目标：\n"
        f"{task_loc}，找到与「图纸尺寸 / 图幅 / 幅面」相关的**唯一字段**，"
        "读出其取值，并给出该取值文字在**当前输入图像**上的包围盒。\n"
        "字段识别规则：\n"
        "1. 目标字段指标题栏中表示**图纸幅面/纸张规格**的属性，常见 label 含："
        "「图纸尺寸」「图幅」「幅面」「Format」「Sheet size」「Size」等（中英均可，以图上印刷为准）。\n"
        "2. 典型 value 示例：A0、A1、A2、A3、A4、A4H、A3+1/2 等；"
        "**不要**把「比例 Scale」「重量 Weight」「页码」误当作图纸尺寸。\n"
        "3. 若标题栏中**不存在**上述字段，设 \"found\": false，其余为 null。\n"
        "4. \"matched_label\"：图上该字段属性名原文（含双语则整段保留）；未找到则为 null。\n"
        "5. \"value\"：该字段取值原文（如 A3）；仅 label 无取值则为 null。\n"
        + scope_text +
        "1. 坐标系：原点左上角 (0,0)，x 向右，y 向下；格式 [x_min, y_min, x_max, y_max]。\n"
        "2. \"box\"：仅框住 **value 可读文字** 所在单元格/区域；"
        "若 label 与 value 在同一格内，则框住该整格。\n"
        "3. 未找到字段、或 value 为空且无可见文字时，\"box\" 为 null。\n"
        + forbid +
        "输出约束：严禁解释文字或 Markdown，仅返回一个 JSON 对象。\n"
        "JSON 结构示例：\n"
        '{"drawing_size_field":{"found":true,"matched_label":"图幅","value":"A3","box":[880,920,960,945]}}\n'
        "未找到：\n"
        '{"drawing_size_field":{"found":false,"matched_label":null,"value":null,"box":null}}'
    )


def build_title_block_region_only_prompt(page_1based: int, total_pages: int) -> str:
    """仅预测标题栏外接矩形（用于裁剪，不抽取字段文本）。"""
    return _page_scope_prefix(page_1based, total_pages) + (
        "角色定义：\n"
        "你是一位精通机械工程图纸版式的专家。\n"
        "任务目标：\n"
        "识别本页图纸中**整块标题栏**的外接矩形（含签署区、参数网格、变更记录、声明等），"
        "仅输出 region 坐标，**不要**提取任何字段文字。\n"
        "坐标规则（相对整页图像，归一化 0–1000）：\n"
        "1. 原点左上角 (0,0)，x 向右，y 向下；格式 [x_min, y_min, x_max, y_max]。\n"
        "2. 顶层键 \"title_block_region\" 为外接矩形；若无标题栏则为 null。\n"
        "输出约束：严禁解释文字或 Markdown，仅返回一个 JSON 对象。\n"
        "示例：{\"title_block_region\":[483,802,952,976]}\n"
        "无标题栏：{\"title_block_region\":null}"
    )


def build_title_block_three_regions_on_crop_prompt(page_1based: int, total_pages: int) -> str:
    """在裁剪后的标题栏图像上，定位三个大块合并单元格 region。"""
    return _page_scope_prefix(page_1based, total_pages) + (
        "角色定义：\n"
        "你是一位精通机械工程图纸标题栏版式的专家。\n"
        "任务说明：\n"
        "当前输入图像为**已从整页裁下的标题栏区域**（仅此一块表格，无主视图/技术要求）。\n"
        "请识别下列三个**合并单元格区域**的外接矩形——"
        "每个 region 须**完整包含**该字段的 label 行（表头文字）及其下方 value 区域（含空白 value 格），"
        "**不要**只框 label 或只框 value；**不要**把三个区域合并为一个框。\n"
        "目标字段：\n"
        "1. **零件名称**（part_name_region）：常见 label「零件名称」「名称」「Part Name」「NAME」「TITLE」等。\n"
        "2. **图纸编号**（drawing_number_region）：常见 label「图纸编号」「图号」「Drawing Number」「DWG NO.」等。\n"
        "3. **图纸类型**（drawing_type_region）：常见 label「图纸类型」「类型」「Drawing Type」等。\n"
        "识别规则：\n"
        "1. 三个 region 通常在标题栏**右侧**上下排列的大格；以图上实际印刷 label 为准。\n"
        "2. 每个对象含：\"found\"、\"matched_label\"（label 原文）、\"value\"（value 原文，无则 null）、\"box\"（合并格外接矩形）。\n"
        "3. 某字段在图上不存在时：\"found\": false，其余为 null。\n"
        "坐标规则（相对**当前裁剪图**，归一化 0–1000）：\n"
        "1. 原点左上角 (0,0)，x 向右，y 向下；格式 [x_min, y_min, x_max, y_max]。\n"
        "2. **禁止**编造看不见的区域；box 须与表格线边界尽量贴合。\n"
        "输出约束：严禁解释文字或 Markdown，仅返回一个 JSON 对象。\n"
        "JSON 结构示例：\n"
        '{"part_name_region":{"found":true,"matched_label":"零件名称","value":"11","box":[620,80,980,360]},'
        '"drawing_number_region":{"found":true,"matched_label":"图纸编号","value":null,"box":[620,360,980,620]},'
        '"drawing_type_region":{"found":true,"matched_label":"图纸类型","value":null,"box":[620,620,980,960]}}'
    )


def build_bom_json_prompt(page_1based: int, total_pages: int) -> str:
    return _page_scope_prefix(page_1based, total_pages) + (
        "角色定义：\n"
        "你是一位专业的机械制造工艺员，擅长解析装配图纸中的零件清单（BOM），能识别复杂表格的行列对应关系。\n"
        "任务目标：\n"
        "请识别本页图纸中的「明细栏」或「零件清单」表格（可能在标题栏上方、左下角或右上角等），"
        "将其提取为动态结构的 JSON。\n"
        "提取规则：\n"
        "1. 表头与动态 Key：表头单元格文字**原样**作为每行 JSON 的 Key，**与图上语言一致**。"
        "若表头**仅为英文**，Key 使用**英文原文**，**禁止译成中文**；"
        "若表头**仅为中文**，Key 用中文原文；"
        "若表头为**中英双语并列**（如「名称 Name」「材料 MATERIAL」），Key 须**完整保留**（可用「中文 / English」写在同一键名），**禁止**只留一半。\n"
        "2. 数据行：遍历表头下（或上，依表格走向）每一行，使 Value 与表头 Key 严格对齐；不得遗漏列。\n"
        "3. 无表头时：根据列数据特征推断列名，\"is_header_inferred\": true；否则 false。\n"
        "4. 完整性：提取全部数据行；空单元格用 null 或空字符串。\n"
        "5. 输出约束：严禁解释文字，仅返回一个 JSON 对象。\n"
        "JSON 结构（必须严格包含顶层键 bom，值为对象数组）：\n"
        '{"bom":[{"序号 / No.":"1","名称 / Name":"示例","数量 / Qty":"1","is_header_inferred":false}]}\n'
        "若本页无明细表，输出：{\"bom\":[]}"
    )


def build_revisions_json_prompt(page_1based: int, total_pages: int) -> str:
    return _page_scope_prefix(page_1based, total_pages) + (
        "角色定义：\n"
        "你是一位专业的质量管控（QA）工程师，能通过工程图纸的变更记录追踪设计演进。\n"
        "任务目标：\n"
        "请识别本页图纸中的「变更栏」「修改记录」或 Revision Table（常在图纸边缘或标题栏旁），提取为结构化 JSON。\n"
        "提取规则：\n"
        "1. **列必须完整（与表头一一对应）**：\n"
        "  - 先完整识读**表头行每一个单元格**的文字（含多行表头、格内换行、斜杠分隔的中英双语）。\n"
        "  - 每个表头单元格的**全文**须原样作为 Key："
        "**若该列表头仅为英文，用英文原文作 Key，勿译成中文**；"
        "若为中英对照则**完整保留**（如「设计 / DESIGNER」「更改描述 / REVISION DESCRIPTION」），"
        "对应数据行 JSON 里的**一个且仅一个** Key；**禁止**合并多列表头为一个 Key，也**禁止**遗漏列。\n"
        "  - 若某列表头由多行文字组成（如「更改标记… / SIGN」），仍将该列表头格内**可见的全部文字**作为该列 Key。\n"
        "2. **数据行取值**：每一数据行中，与表头列对齐的单元格均须输出；值为「/」、空白或未填写时，用 JSON null 或字符串 \"/\" **与图一致**即可，**但不得省略该 Key**。\n"
        "3. **严禁编造列（防幻觉）**：\n"
        "  - 对象中出现的每个 Key，必须能在**当前变更表表头**中找到对应印刷文字，或与**无表头时实际列数**严格对应。\n"
        "  - **禁止**添加图中**不存在**的列名（例如整行无任何日期格却输出「日期」；禁止用空字符串占位凑标准列）。\n"
        "  - **无表头或表头极简**（如仅两行两列数据、无任何列名印刷）时：每条记录使用 **col_1、col_2、…** 作为键名表示从左到右的列，"
        "值为对应格内文字；并设 \"is_header_inferred\": true。**禁止**在此情形下臆造「日期」「审核人」等未在图中出现的键名。\n"
        "4. 有表头时 \"is_header_inferred\" 一般为 false；仅当表头部分文字靠推断补全时为 true。\n"
        "5. 完整性：按图纸自上而下（或规定方向）提取**全部**变更记录行。\n"
        "6. 输出约束：严禁解释文字，仅返回一个 JSON 对象。\n"
        "JSON 结构（必须严格包含顶层键 revisions，值为数组，每元素为「表头 Key → 单元格值」的对象）：\n"
        '{"revisions":[{"版本 / REV":"001","设计 / DESIGNER":"张三","日期 / DATE":"2020.11.09","is_header_inferred":false}]}\n'
        "若无变更栏或无任何记录，输出：{\"revisions\":[]}"
    )


def build_technical_requirements_json_prompt(
    page_1based: int, total_pages: int, with_region: Optional[bool] = None
) -> str:
    with_region = WITH_REGION_BOX if with_region is None else with_region
    base = _page_scope_prefix(page_1based, total_pages) + (
        "角色定义：\n"
        "你是一位严谨的工程图纸审核员，能准确捕捉加工、装配、材料处理及检验等文字性指令。\n"
        "任务目标：\n"
        "识别并定位本页图纸中的**技术要求文字区域**，提取为结构化 JSON。\n"
        "识别与定位规则：\n"
        "1. 关键词触发：技术要求、要求、注、备注、说明；Technical requirement(s)、Note(s)、Requirement(s) 等。\n"
        "2. 视觉位置：常在标题栏左侧或上方，也可能在左下角空白区。\n"
        "3. 无标识：若存在明显带编号的多段文字（如 1. 2. 3. 或 ①②③），即使无上述关键词，也可识别为技术要求。\n"
        "4. 未发现：全图无此类文字块时，顶层键 technical_requirements 必须为 JSON null（不是字符串 \"null\"）。\n"
        "提取与格式化：\n"
        "1. 每条独立要求为数组中的一个字符串元素。\n"
        "2. 保留原始编号（如「1.」「2.」）。\n"
        "3. 排版折行合并为一条字符串。\n"
        "4. 若同一条要求**中英双语并列**，须**整段保留**在同一字符串中（不要翻译或删减某一种语言）；"
        "**若条文仅为英文**，保持**英文原文**输出。\n"
        "5. 去除明显不属于条文内容的干扰描述（非删除真实条文）。\n"
    )
    if with_region:
        base += (
            "6. 整块区域坐标（相对整页图像，归一化 0–1000）：\n"
            "  - 坐标系：原点左上角 (0,0)，x 向右增大，y 向下增大。\n"
            "  - 格式：[x_min, y_min, x_max, y_max]，均为 0–1000 数值，且 x_min < x_max、y_min < y_max。\n"
            "  - 顶层必须输出 \"technical_requirements_region\"：整块技术要求文字区域的外接矩形"
            "（含「技术要求」等标题及全部编号条目文字）；若无该区域则为 null。\n"
            "  - **禁止**为每条 technical_requirements 单独输出 box 或逐行坐标。\n"
            "7. 输出约束：严禁解释文字，仅返回一个 JSON 对象。\n"
            "JSON 结构示例：\n"
            '{"technical_requirements_region":[50,820,350,970],'
            '"technical_requirements":["1. 零件热处理：调质235HB。","2. 未注倒角为C1.0。"]}\n'
            "若无该区域：\n"
            '{"technical_requirements_region":null,"technical_requirements":null}'
        )
    else:
        base += (
            "6. 输出约束：严禁解释文字，仅返回一个 JSON 对象。\n"
            "JSON 结构示例：\n"
            '{"technical_requirements":["1. 零件热处理：调质235HB。","2. 未注倒角为C1.0。"]}\n'
            "若无该区域：\n"
            '{"technical_requirements":null}'
        )
    return base


# ---------------------------------------------------------------------------
# VLM 流式调用与解析
# ---------------------------------------------------------------------------
def _strip_markdown_code_fence(text: str) -> str:
    t = (text or "").strip()
    if not t.startswith("```"):
        return t
    lines = t.split("\n")
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    while lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines).strip()


def _parse_json_object_from_model_text(doc_str: str) -> Dict[str, Any]:
    """从模型完整输出中解析「第一个 JSON 对象」。"""
    s = (doc_str or "").strip()
    if not s:
        raise ValueError("模型输出为空")
    if s.startswith("```"):
        s = _strip_markdown_code_fence(s)
    dec = json.JSONDecoder()
    pos = 0
    while pos < len(s):
        i = s.find("{", pos)
        if i < 0:
            break
        try:
            obj, end = dec.raw_decode(s, i)
        except json.JSONDecodeError:
            pos = i + 1
            continue
        if isinstance(obj, dict):
            return obj
        pos = end if end > pos else i + 1
    err_tail = (doc_str or "")[:240].replace("\n", " ")
    raise ValueError(f"未找到合法 JSON 对象。输出片段: {err_tail}…")


def _data_uri_list_to_ollama_b64_images(base64_image_uris: List[str]) -> List[str]:
    """Ollama 要求 images 为纯 base64 字符串，不含 data:image/... 前缀。"""
    out: List[str] = []
    for uri in base64_image_uris:
        u = (uri or "").strip()
        if not u:
            continue
        if u.startswith("data:") and "," in u:
            out.append(u.split(",", 1)[1].strip())
        else:
            out.append(u)
    return out


def _openai_compatible_vision_chat_streaming_json_object(
    base64_image_uris: List[str],
    prompt_text: str,
    api_base_url: str,
    model_name: str,
    api_token: str,
    status_callback: Optional[Callable[[str], None]] = None,
    max_tokens: int = 8192,
    timing_label: str = "openai_chat",
) -> Tuple[Dict[str, Any], Dict[str, Any], str]:
    """OpenAI 兼容 POST {base}/chat/completions，流式 SSE。"""

    def notify(msg: str) -> None:
        if status_callback:
            status_callback(msg)

    content_list = [{"type": "text", "text": prompt_text}]
    for b64_uri in base64_image_uris:
        content_list.append({"type": "image_url", "image_url": {"url": b64_uri}})

    input_json = {
        "model": model_name,
        "temperature": 0.1,
        "top_p": 0.8,
        "presence_penalty": 1.5,
        "messages": [{"role": "user", "content": content_list}],
        "max_tokens": max_tokens,
        "stream": True,
        "chat_template_kwargs": {"enable_thinking": False},
        "enable_thinking": False,
    }

    ai_url = f"{api_base_url.rstrip('/')}/chat/completions"
    session = requests.Session()
    headers = {"Content-Type": "application/json"}
    headers.update(_openai_auth_headers(api_token))
    session.headers.update(headers)

    prompt_chars = len(prompt_text)
    notify("已发送至 OpenAI 兼容接口，等待响应...")

    doc_str = ""
    t0 = time.time()
    first_line_t: Optional[float] = None
    first_token_time: Optional[float] = None
    sse_line_count = 0
    delta_with_content = 0

    try:
        with session.post(ai_url, json=input_json, stream=True) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                if line:
                    if first_line_t is None:
                        first_line_t = time.time()
                    sse_line_count += 1
                    line = line.decode("utf-8")
                    if line.startswith("data: "):
                        data_str = line[6:]
                        if data_str.strip() == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_str)
                            choices = chunk.get("choices", [])
                            if choices:
                                delta = choices[0].get("delta", {})
                                content = delta.get("content", "")
                                if content:
                                    doc_str += content
                                    delta_with_content += 1
                                    if first_token_time is None:
                                        first_token_time = time.time()
                                        notify(f"首字延迟 {first_token_time - t0:.2f}s，正在生成…")
                        except Exception:
                            pass
        t2 = time.time()
        total_time = t2 - t0
        char_speed = len(doc_str) / total_time if total_time > 0 else 0
    except requests.exceptions.RequestException as e:
        _log(f"[计时:openai] {timing_label} 请求失败 type={type(e).__name__} error={str(e)[:200]}")
        _log_text_vlm_error(ai_url, model_name, e)
        raise ValueError(f"网络请求失败: {e}") from e

    img_note = f" | 图URI数={len(base64_image_uris)}"
    _stream_timing_log(
        "openai",
        timing_label,
        t0,
        first_line_t,
        first_token_time,
        t2,
        sse_line_count,
        len(doc_str),
        prompt_chars,
        extra=img_note + f" | 含content的delta≈{delta_with_content}",
    )
    fl = (first_line_t - t0) if first_line_t else None
    ft = (first_token_time - t0) if first_token_time else None
    part_a = f"流式汇总[{timing_label}] OpenAI: 首SSE行 {fl:.2f}s" if fl is not None else f"流式汇总[{timing_label}] OpenAI: 首SSE行 n/a"
    part_b = (
        f"  → 首字 {ft:.2f}s | 流式 {total_time:.2f}s | δ块 {delta_with_content} | 输出 {len(doc_str)} 字"
        if ft is not None
        else f"  → 首字 n/a | 流式 {total_time:.2f}s | δ块 {delta_with_content} | 输出 {len(doc_str)} 字"
    )
    notify(part_a)
    notify(part_b)

    notify("本段模型输出完毕，正在解析 JSON…")
    t_parse0 = time.time()
    try:
        parsed = _parse_json_object_from_model_text(doc_str)
    except ValueError as e:
        _log_text_vlm_error(ai_url, model_name, e, detail=doc_str)
        err = ValueError(str(e))
        setattr(err, "raw_output", doc_str)
        raise err from e
    parse_ms = (time.time() - t_parse0) * 1000.0
    _log(f"[计时:openai] {timing_label} | JSON解析={parse_ms:.1f}ms")
    notify(f"JSON解析耗时 {parse_ms:.0f}ms")

    metrics = {
        "total_time": total_time,
        "speed": char_speed,
        "first_latency": (first_token_time - t0) if first_token_time else 0.0,
        "backend": "openai",
        "stream_debug": {
            "timing_label": timing_label,
            "first_stream_line_s": (first_line_t - t0) if first_line_t else None,
            "first_content_s": (first_token_time - t0) if first_token_time else None,
            "stream_wall_s": total_time,
            "parse_ms": parse_ms,
            "sse_raw_lines": sse_line_count,
            "delta_with_content": delta_with_content,
            "output_chars": len(doc_str),
            "prompt_chars": prompt_chars,
        },
    }
    return parsed, metrics, doc_str


def _ollama_vision_chat_streaming_json_object(
    base64_image_uris: List[str],
    prompt_text: str,
    ollama_host: str,
    model_name: str,
    status_callback: Optional[Callable[[str], None]] = None,
    max_tokens: int = 8192,
    timing_label: str = "ollama_chat",
) -> Tuple[Dict[str, Any], Dict[str, Any], str]:
    """Ollama POST /api/chat，流式 NDJSON（与官方 curl / Python SDK 行为一致）。"""

    def notify(msg: str) -> None:
        if status_callback:
            status_callback(msg)

    images = _data_uri_list_to_ollama_b64_images(base64_image_uris)
    if not images:
        raise ValueError("Ollama 多模态调用需要至少一张图像（Base64）")

    url = f"{ollama_host.rstrip('/')}/api/chat"
    payload = {
        "model": model_name,
        "messages": [
            {
                "role": "user",
                "content": prompt_text,
                "images": images,
            }
        ],
        "stream": True,
        "think": OLLAMA_THINK_ENABLED,
        "options": {
            "temperature": 0.1,
            "num_predict": max_tokens,
        },
    }

    prompt_chars = len(prompt_text)
    image_b64_bytes = sum(len(x) for x in images)

    if not OLLAMA_THINK_ENABLED:
        _log("[ollama] 已设置 think=false（关闭思考链，可缩短首字前时间）")
    else:
        _log("[ollama] think=true（开启思考链）")

    notify(f"已发送至 Ollama ({model_name})，等待响应...")

    doc_str = ""
    t0 = time.time()
    first_line_t: Optional[float] = None
    first_token_time: Optional[float] = None
    ndjson_lines = 0
    ndjson_parsed = 0
    content_chunks = 0
    thinking_hits = 0
    thinking_chars = 0
    last_chunk: Optional[Dict[str, Any]] = None

    try:
        with requests.post(url, json=payload, stream=True, timeout=600) as r:
            r.raise_for_status()
            for raw in r.iter_lines(decode_unicode=True):
                if not raw:
                    continue
                line = raw.strip()
                if not line:
                    continue
                ndjson_lines += 1
                if first_line_t is None:
                    first_line_t = time.time()
                try:
                    chunk = json.loads(line)
                except json.JSONDecodeError:
                    continue
                ndjson_parsed += 1
                last_chunk = chunk
                err = chunk.get("error")
                if err is not None and err != "":
                    raise ValueError(
                        f"Ollama 返回错误: {err!r}（请核对 ollama 版本、显存与模型 tag 的 Input 是否含 Image；"
                        f"参见 https://ollama.com/library 对应模型的 tags 页）"
                    )
                msg = chunk.get("message") or {}
                piece = msg.get("content") or ""
                if piece:
                    doc_str += piece
                    content_chunks += 1
                    if first_token_time is None:
                        first_token_time = time.time()
                        notify(f"首字延迟 {first_token_time - t0:.2f}s，正在生成…")
                th = msg.get("thinking")
                if th:
                    thinking_hits += 1
                    thinking_chars += len(th) if isinstance(th, str) else 0
                if chunk.get("done") is True:
                    break
        t2 = time.time()
        total_time = t2 - t0
        char_speed = len(doc_str) / total_time if total_time > 0 else 0
    except requests.exceptions.RequestException as e:
        raise ValueError(f"Ollama 请求失败: {e}") from e

    # 部分 Ollama/模型在流式下不把正文拆进增量 content，仅在最后一包带全文
    if (not doc_str.strip()) and last_chunk is not None:
        lm = last_chunk.get("message") or {}
        tail = lm.get("content")
        if isinstance(tail, str) and tail.strip():
            doc_str = tail
            content_chunks = max(content_chunks, 1)
            if first_token_time is None:
                first_token_time = t2
            _log(
                f"[ollama] {timing_label} 增量 content 始终为空，已从最后一包 message.content 回填 "
                f"{len(doc_str)} 字（若仍非 JSON 请检查模型或改非流式）"
            )

    if not OLLAMA_THINK_ENABLED and thinking_chars > 500:
        _log(
            f"[ollama] 提示：已传 think=false，但仍收到较多 thinking（≈{thinking_chars} 字）。"
            f"当前模型标签（如 qwen3-vl:30b）可能忽略该开关，可换 *-instruct 变体或升级 Ollama。"
        )

    extra = f" | 图Base64≈{image_b64_bytes}字节 | NDJSON行={ndjson_lines} | 可解析块={ndjson_parsed} | content块={content_chunks}"
    if thinking_chars > 0:
        extra += f" | thinking字段≈{thinking_chars}字({thinking_hits}包)"
    _stream_timing_log(
        "ollama",
        timing_label,
        t0,
        first_line_t,
        first_token_time,
        t2,
        ndjson_lines,
        len(doc_str),
        prompt_chars,
        extra=extra,
    )
    fl = (first_line_t - t0) if first_line_t else None
    ft = (first_token_time - t0) if first_token_time else None
    part_a = f"流式汇总[{timing_label}] Ollama: 首NDJSON行 {fl:.2f}s" if fl is not None else f"流式汇总[{timing_label}] Ollama: 首NDJSON行 n/a"
    part_b = (
        f"  → 首字 {ft:.2f}s | 流式 {total_time:.2f}s | content块 {content_chunks} | 输出 {len(doc_str)} 字"
        if ft is not None
        else f"  → 首字 n/a（可能仅在最后一包给出全文）| 流式 {total_time:.2f}s | content块 {content_chunks} | 输出 {len(doc_str)} 字"
    )
    notify(part_a)
    notify(part_b)
    if first_token_time is None and len(doc_str) > 0:
        notify("  → 说明：未收到流式增量 content，但最终拼接长度>0，请对照 [计时:ollama] 首流式行 vs 输出字数")

    notify("本段模型输出完毕，正在解析 JSON…")
    t_parse0 = time.time()
    try:
        parsed = _parse_json_object_from_model_text(doc_str)
    except ValueError as e:
        err = ValueError(str(e))
        setattr(err, "raw_output", doc_str)
        raise err from e
    parse_ms = (time.time() - t_parse0) * 1000.0
    _log(f"[计时:ollama] {timing_label} | JSON解析={parse_ms:.1f}ms")
    notify(f"JSON解析耗时 {parse_ms:.0f}ms")

    metrics = {
        "total_time": total_time,
        "speed": char_speed,
        "first_latency": (first_token_time - t0) if first_token_time else 0.0,
        "backend": "ollama",
        "stream_debug": {
            "timing_label": timing_label,
            "first_stream_line_s": (first_line_t - t0) if first_line_t else None,
            "first_content_s": (first_token_time - t0) if first_token_time else None,
            "stream_wall_s": total_time,
            "parse_ms": parse_ms,
            "ndjson_lines": ndjson_lines,
            "ndjson_parsed_ok": ndjson_parsed,
            "content_chunks": content_chunks,
            "thinking_chars": thinking_chars,
            "thinking_hits": thinking_hits,
            "output_chars": len(doc_str),
            "prompt_chars": prompt_chars,
            "image_b64_bytes": image_b64_bytes,
        },
    }
    return parsed, metrics, doc_str


def _vision_chat_streaming_json_object(
    base64_image_uris: List[str],
    prompt_text: str,
    api_base_url: str,
    model_name: str,
    api_token: str,
    status_callback: Optional[Callable[[str], None]] = None,
    max_tokens: int = 8192,
    timing_label: str = "vlm_json",
) -> Tuple[Dict[str, Any], Dict[str, Any], str]:
    """
    多模态流式请求，返回 (parsed_json_dict, metrics_dict, raw_model_text)。
    由脚本顶部全局常量 VLM_BACKEND 选择 openai 或 ollama。
    - openai：api_base_url 为 OpenAI 兼容根路径（如 .../v1），需 Authorization。
    - ollama：api_base_url 传 Ollama 根地址（如 http://localhost:11434），忽略 api_token。
    """
    if _vlm_backend() == "ollama":
        return _ollama_vision_chat_streaming_json_object(
            base64_image_uris,
            prompt_text,
            ollama_host=api_base_url,
            model_name=model_name,
            status_callback=status_callback,
            max_tokens=max_tokens,
            timing_label=timing_label,
        )
    return _openai_compatible_vision_chat_streaming_json_object(
        base64_image_uris,
        prompt_text,
        api_base_url,
        model_name,
        api_token,
        status_callback=status_callback,
        max_tokens=max_tokens,
        timing_label=timing_label,
    )


def _normalize_norm_box(raw: Any) -> Optional[List[float]]:
    """将模型输出的 box 规范为 [x_min, y_min, x_max, y_max]（0–1000），非法则返回 None。"""
    if raw is None:
        return None
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        return None
    try:
        vals = [float(x) for x in raw]
    except (TypeError, ValueError):
        return None
    if all(0.0 <= v <= 1.0 for v in vals) and max(vals) <= 1.0:
        vals = [v * 1000.0 for v in vals]
    x1, y1, x2, y2 = vals
    if x1 > x2:
        x1, x2 = x2, x1
    if y1 > y2:
        y1, y2 = y2, y1
    if x2 - x1 < 1.0 or y2 - y1 < 1.0:
        return None
    return [x1, y1, x2, y2]


def _norm_box_to_pixel_rect(box: List[float], width: int, height: int) -> Optional[fitz.Rect]:
    if width <= 0 or height <= 0:
        return None
    x1 = box[0] / 1000.0 * width
    y1 = box[1] / 1000.0 * height
    x2 = box[2] / 1000.0 * width
    y2 = box[3] / 1000.0 * height
    x1, x2 = sorted((x1, x2))
    y1, y2 = sorted((y1, y2))
    pad = 1.0
    x1 = max(0.0, min(float(width), x1))
    y1 = max(0.0, min(float(height), y1))
    x2 = max(0.0, min(float(width), x2))
    y2 = max(0.0, min(float(height), y2))
    if x2 - x1 < pad or y2 - y1 < pad:
        return None
    return fitz.Rect(x1, y1, x2, y2)


def map_crop_norm_box_to_page_norm(
    crop_box: List[float],
    crop_meta: Dict[str, Any],
    page_width: int,
    page_height: int,
) -> Optional[List[float]]:
    """将 crop 内 0–1000 box 映射回整页 0–1000 box。"""
    rect = crop_meta.get("page_pixel_rect")
    if not rect or len(rect) != 4:
        return None
    cx0, cy0, cx1, cy1 = [float(x) for x in rect]
    cw = max(1.0, cx1 - cx0)
    ch = max(1.0, cy1 - cy0)
    x1 = cx0 + crop_box[0] / 1000.0 * cw
    y1 = cy0 + crop_box[1] / 1000.0 * ch
    x2 = cx0 + crop_box[2] / 1000.0 * cw
    y2 = cy0 + crop_box[3] / 1000.0 * ch
    return _normalize_norm_box(
        [
            x1 / page_width * 1000.0,
            y1 / page_height * 1000.0,
            x2 / page_width * 1000.0,
            y2 / page_height * 1000.0,
        ]
    )


def crop_raster_by_norm_box(
    raster: RasterPageImage,
    norm_box: List[float],
    pad_px: int = TITLE_BLOCK_CROP_PAD_PX,
) -> Tuple[Optional[RasterPageImage], Optional[Dict[str, Any]]]:
    """按整页归一化 box 裁剪 PNG，返回 (crop_raster, crop_meta)。"""
    rect = _norm_box_to_pixel_rect(norm_box, raster.width, raster.height)
    if rect is None:
        return None, None
    x0 = max(0, int(rect.x0) - pad_px)
    y0 = max(0, int(rect.y0) - pad_px)
    x1 = min(raster.width, int(rect.x1) + pad_px)
    y1 = min(raster.height, int(rect.y1) + pad_px)
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None, None

    doc = fitz.open()
    try:
        page = doc.new_page(width=raster.width, height=raster.height)
        page.insert_image(page.rect, stream=raster.png_bytes)
        clip = fitz.Rect(x0, y0, x1, y1)
        pix = page.get_pixmap(clip=clip)
        crop = RasterPageImage(png_bytes=pix.tobytes("png"), width=pix.width, height=pix.height)
        meta = {
            "page_pixel_rect": [x0, y0, x1, y1],
            "crop_width": pix.width,
            "crop_height": pix.height,
            "pad_px": pad_px,
        }
        return crop, meta
    finally:
        doc.close()


def _normalize_title_block_region(obj: Dict[str, Any]) -> Optional[List[float]]:
    return _normalize_norm_box(obj.get("title_block_region"))


def _normalize_title_block_rows(obj: Dict[str, Any]) -> List[Any]:
    v = obj.get("title_block")
    if v is None:
        return []
    if not isinstance(v, list):
        return []
    out: List[Any] = []
    for item in v:
        if not isinstance(item, dict):
            out.append(item)
            continue
        row = dict(item)
        if "box" in row:
            row.pop("box", None)
        out.append(row)
    return out


def _normalize_technical_requirements_region(obj: Dict[str, Any]) -> Optional[List[float]]:
    return _normalize_norm_box(obj.get("technical_requirements_region"))


def _draw_region_overlay(
    page: fitz.Page,
    box: Optional[List[float]],
    w: int,
    h: int,
    label: str,
    color: Tuple[float, float, float],
    line_width: float,
    font_size: int,
) -> bool:
    region = _normalize_norm_box(box)
    if not region:
        return False
    rect = _norm_box_to_pixel_rect(region, w, h)
    if not rect:
        return False
    shape = page.new_shape()
    shape.draw_rect(rect)
    shape.finish(color=color, width=line_width)
    shape.commit()
    page.insert_text(
        fitz.Point(rect.x0 + 2, max(font_size, rect.y0 - 2)),
        label,
        fontsize=font_size,
        color=color,
    )
    return True


def render_regions_box_visualization(
    raster: RasterPageImage,
    title_block_region: Optional[List[float]],
    technical_requirements_region: Optional[List[float]],
    out_path: str,
) -> int:
    """
    在原图上叠加各块整体 region 框，返回成功绘制的框数量。
    - 标题栏：绿色
    - 技术要求：蓝色
    """
    w, h = raster.width, raster.height
    drawn = 0
    font_size = max(8, min(w, h) // 120)
    line_main = max(2.0, min(w, h) / 800.0)

    doc = fitz.open()
    try:
        page = doc.new_page(width=w, height=h)
        page.insert_image(page.rect, stream=raster.png_bytes)

        if _draw_region_overlay(
            page,
            title_block_region,
            w,
            h,
            "title_block_region",
            (0.0, 0.75, 0.2),
            line_main,
            font_size,
        ):
            drawn += 1

        if _draw_region_overlay(
            page,
            technical_requirements_region,
            w,
            h,
            "technical_requirements_region",
            (0.15, 0.35, 0.95),
            line_main,
            font_size,
        ):
            drawn += 1

        pix = page.get_pixmap()
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        pix.save(out_path)
        return drawn
    finally:
        doc.close()


def _normalize_drawing_size_field(obj: Dict[str, Any]) -> Dict[str, Any]:
    raw = obj.get("drawing_size_field")
    if not isinstance(raw, dict):
        return {"found": False, "matched_label": None, "value": None, "box": None}
    found = bool(raw.get("found"))
    label = raw.get("matched_label")
    if label is not None and not isinstance(label, str):
        label = str(label)
    value = raw.get("value")
    if value is not None and not isinstance(value, str):
        value = str(value)
    box = _normalize_norm_box(raw.get("box"))
    if not found:
        return {"found": False, "matched_label": None, "value": None, "box": None}
    return {
        "found": True,
        "matched_label": label,
        "value": value,
        "box": box,
    }


def _normalize_title_block_region_field(obj: Dict[str, Any], key: str) -> Dict[str, Any]:
    raw = obj.get(key)
    if not isinstance(raw, dict):
        return {"found": False, "matched_label": None, "value": None, "box_crop": None, "box_on_page": None}
    found = bool(raw.get("found"))
    label = raw.get("matched_label")
    if label is not None and not isinstance(label, str):
        label = str(label)
    value = raw.get("value")
    if value is not None and not isinstance(value, str):
        value = str(value)
    box = _normalize_norm_box(raw.get("box"))
    if not found:
        return {"found": False, "matched_label": None, "value": None, "box_crop": None, "box_on_page": None}
    return {
        "found": True,
        "matched_label": label,
        "value": value,
        "box_crop": box,
        "box_on_page": None,
    }


def _normalize_three_title_block_regions(
    obj: Dict[str, Any],
    crop_meta: Optional[Dict[str, Any]],
    page_width: int,
    page_height: int,
) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for key, _, _ in TITLE_BLOCK_THREE_REGION_VIS:
        item = _normalize_title_block_region_field(obj, key)
        if item.get("found") and item.get("box_crop") and crop_meta:
            mapped = map_crop_norm_box_to_page_norm(
                item["box_crop"], crop_meta, page_width, page_height
            )
            item["box_on_page"] = mapped
        out[key] = item
    return out


def render_title_block_three_regions_visualization(
    raster: RasterPageImage,
    regions: Dict[str, Dict[str, Any]],
    out_path: str,
    use_page_coords: bool = False,
) -> int:
    """在 crop 或整页上叠加三块合并 region。"""
    w, h = raster.width, raster.height
    font_size = max(8, min(w, h) // 100)
    line_w = max(2.0, min(w, h) / 600.0)
    drawn = 0

    doc = fitz.open()
    try:
        page = doc.new_page(width=w, height=h)
        page.insert_image(page.rect, stream=raster.png_bytes)

        for key, vis_label, color in TITLE_BLOCK_THREE_REGION_VIS:
            item = regions.get(key) or {}
            if not item.get("found"):
                continue
            box = item.get("box_on_page") if use_page_coords else item.get("box_crop")
            label = vis_label
            if item.get("value"):
                label = f"{vis_label}/{item['value']}"
            elif item.get("matched_label"):
                label = str(item["matched_label"])
            if _draw_region_overlay(page, box, w, h, label, color, line_w, font_size):
                drawn += 1

        pix = page.get_pixmap()
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        pix.save(out_path)
        return drawn
    finally:
        doc.close()


def extract_title_block_crop_three_regions_page(
    src: RasterPageSource,
    api_base_url: str,
    model_name: str,
    api_token: str,
    status_callback: Optional[Callable[[str], None]] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, str], Optional[RasterPageImage], Optional[RasterPageImage]]:
    """两阶段：整页 title_block_region → crop → 三块合并 region。"""
    page_1 = src.page_1based
    total_pages = src.total_pages

    def notify(msg: str) -> None:
        if status_callback:
            status_callback(msg)

    raster = source_page_to_raster(src, status_callback=notify)
    b64_page = raster.base64_uri

    title_block_region: Optional[List[float]] = None
    crop_raster: Optional[RasterPageImage] = None
    crop_meta: Optional[Dict[str, Any]] = None
    three_regions: Dict[str, Dict[str, Any]] = {
        key: {"found": False, "matched_label": None, "value": None, "box_crop": None, "box_on_page": None}
        for key, _, _ in TITLE_BLOCK_THREE_REGION_VIS
    }

    raw_map: Dict[str, str] = {"title_block_region": "", "three_regions_on_crop": ""}
    errors: Dict[str, str] = {}
    total_time = 0.0
    first_latency = 0.0
    stream_timings: List[Dict[str, Any]] = []

    def _merge_metrics(m: Dict[str, Any]) -> None:
        nonlocal total_time, first_latency
        total_time += float(m.get("total_time") or 0)
        if first_latency == 0.0:
            first_latency = float(m.get("first_latency") or 0)
        sd = m.get("stream_debug")
        if isinstance(sd, dict):
            stream_timings.append(sd)

    notify(f"第 {page_1}/{total_pages} 页 · [1/2] 预测标题栏 region（用于裁剪）…")
    try:
        d, m, raw = _vision_chat_streaming_json_object(
            [b64_page],
            build_title_block_region_only_prompt(page_1, total_pages),
            api_base_url,
            model_name,
            api_token,
            status_callback=notify,
            timing_label="title_block_region",
        )
        raw_map["title_block_region"] = raw
        title_block_region = _normalize_title_block_region(d)
        _merge_metrics(m)
    except Exception as e:
        errors["title_block_region"] = str(e)
        raw_map["title_block_region"] = getattr(e, "raw_output", "") or ""

    if title_block_region:
        crop_raster, crop_meta = crop_raster_by_norm_box(raster, title_block_region)
        if crop_raster is None:
            errors["title_block_crop"] = "title_block_region 无法裁剪为有效图像"
    else:
        errors["title_block_crop"] = "未得到 title_block_region，跳过裁剪"

    if crop_raster is not None:
        notify(
            f"第 {page_1}/{total_pages} 页 · [2/2] 在标题栏 crop 上定位"
            "「零件名称 / 图纸编号 / 图纸类型」三块合并 region…"
        )
        try:
            d, m, raw = _vision_chat_streaming_json_object(
                [crop_raster.base64_uri],
                build_title_block_three_regions_on_crop_prompt(page_1, total_pages),
                api_base_url,
                model_name,
                api_token,
                status_callback=notify,
                timing_label="three_regions_on_crop",
            )
            raw_map["three_regions_on_crop"] = raw
            three_regions = _normalize_three_title_block_regions(
                d, crop_meta, raster.width, raster.height
            )
            _merge_metrics(m)
        except Exception as e:
            errors["three_regions_on_crop"] = str(e)
            raw_map["three_regions_on_crop"] = getattr(e, "raw_output", "") or ""

    found_count = sum(1 for v in three_regions.values() if v.get("found"))
    result = {
        "title_block_region": title_block_region,
        "title_block_crop_meta": crop_meta,
        **three_regions,
    }
    metrics: Dict[str, Any] = {
        "experiment_mode": "title_block_crop_three_regions",
        "total_time": total_time,
        "first_latency": first_latency,
        "page": page_1,
        "source_path": src.path,
        "is_pdf": src.is_pdf,
        "vlm_backend": _vlm_backend(),
        "stream_timings": stream_timings,
        "raster_width": raster.width,
        "raster_height": raster.height,
        "raster_dpi": TITLE_BLOCK_RASTER_DPI,
        "crop_width": crop_raster.width if crop_raster else None,
        "crop_height": crop_raster.height if crop_raster else None,
        "three_regions_found_count": found_count,
    }
    if errors:
        metrics["errors"] = errors

    return result, metrics, raw_map, raster, crop_raster


def save_title_block_crop_three_regions_outputs(
    page_dir: str,
    result: Dict[str, Any],
    metrics: Dict[str, Any],
    raw_map: Dict[str, str],
    raster: Optional[RasterPageImage] = None,
    crop_raster: Optional[RasterPageImage] = None,
) -> None:
    payload = dict(result)
    _write_text(
        os.path.join(page_dir, "title_block_three_regions.json"),
        json.dumps(payload, ensure_ascii=False, indent=2),
    )
    _write_text(os.path.join(page_dir, "title_block_region_vlm_raw.txt"), raw_map.get("title_block_region") or "")
    _write_text(
        os.path.join(page_dir, "title_block_three_regions_vlm_raw.txt"),
        raw_map.get("three_regions_on_crop") or "",
    )

    regions = {
        key: result.get(key) or {}
        for key, _, _ in TITLE_BLOCK_THREE_REGION_VIS
    }

    if raster is not None:
        os.makedirs(page_dir, exist_ok=True)
        with open(os.path.join(page_dir, "page_raster.png"), "wb") as f:
            f.write(raster.png_bytes)
        metrics["page_raster"] = "page_raster.png"

    if crop_raster is not None:
        with open(os.path.join(page_dir, "title_block_crop.png"), "wb") as f:
            f.write(crop_raster.png_bytes)
        metrics["title_block_crop"] = "title_block_crop.png"

    if SAVE_BOX_VISUALIZATION and crop_raster is not None:
        p_crop = os.path.join(page_dir, "title_block_three_regions_on_crop_vis.png")
        n_crop = render_title_block_three_regions_visualization(
            crop_raster, regions, p_crop, use_page_coords=False
        )
        metrics["title_block_three_regions_on_crop_vis"] = os.path.basename(p_crop)
        metrics["three_regions_boxes_on_crop"] = n_crop

    if SAVE_BOX_VISUALIZATION and raster is not None and result.get("title_block_region"):
        p_page = os.path.join(page_dir, "title_block_three_regions_on_page_vis.png")
        w, h = raster.width, raster.height
        font_size = max(8, min(w, h) // 120)
        line_main = max(2.0, min(w, h) / 800.0)
        doc = fitz.open()
        try:
            page = doc.new_page(width=w, height=h)
            page.insert_image(page.rect, stream=raster.png_bytes)
            n_page = 0
            if _draw_region_overlay(
                page, result.get("title_block_region"), w, h, "title_block_crop",
                (0.0, 0.75, 0.2), line_main, font_size,
            ):
                n_page += 1
            for key, vis_label, color in TITLE_BLOCK_THREE_REGION_VIS:
                item = regions.get(key) or {}
                if item.get("found") and item.get("box_on_page"):
                    if _draw_region_overlay(
                        page, item.get("box_on_page"), w, h, vis_label, color, line_main, font_size
                    ):
                        n_page += 1
            pix = page.get_pixmap()
            pix.save(p_page)
            metrics["title_block_three_regions_on_page_vis"] = os.path.basename(p_page)
            metrics["three_regions_boxes_on_page"] = n_page
        finally:
            doc.close()

    _write_text(os.path.join(page_dir, "metrics.txt"), json.dumps(metrics, ensure_ascii=False, indent=2))


def render_drawing_size_field_box_visualization(
    raster: RasterPageImage,
    field: Dict[str, Any],
    out_path: str,
) -> int:
    """在原图上叠加「图纸尺寸」字段预测框（红色）。"""
    w, h = raster.width, raster.height
    font_size = max(8, min(w, h) // 120)
    line_w = max(2.0, min(w, h) / 800.0)

    doc = fitz.open()
    try:
        page = doc.new_page(width=w, height=h)
        page.insert_image(page.rect, stream=raster.png_bytes)

        label_parts: List[str] = ["drawing_size"]
        if field.get("matched_label"):
            label_parts.append(str(field["matched_label"]))
        if field.get("value"):
            label_parts.append(str(field["value"]))
        vis_label = " / ".join(label_parts)
        if len(vis_label) > 40:
            vis_label = vis_label[:37] + "..."

        drawn = 0
        if _draw_region_overlay(
            page,
            field.get("box"),
            w,
            h,
            vis_label,
            (1.0, 0.15, 0.15),
            line_w,
            font_size,
        ):
            drawn += 1

        pix = page.get_pixmap()
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        pix.save(out_path)
        return drawn
    finally:
        doc.close()


def render_drawing_size_compare_on_page(
    raster: RasterPageImage,
    field_on_page: Dict[str, Any],
    field_from_crop: Dict[str, Any],
    title_block_region: Optional[List[float]],
    out_path: str,
) -> int:
    """整页对比可视化：绿=标题栏 region，红=整页预测，橙=crop 映射回整页。"""
    w, h = raster.width, raster.height
    font_size = max(8, min(w, h) // 120)
    line_main = max(2.0, min(w, h) / 800.0)

    doc = fitz.open()
    try:
        page = doc.new_page(width=w, height=h)
        page.insert_image(page.rect, stream=raster.png_bytes)
        drawn = 0

        if _draw_region_overlay(
            page, title_block_region, w, h, "title_block_crop",
            (0.0, 0.75, 0.2), line_main, font_size,
        ):
            drawn += 1

        if field_on_page.get("found") and field_on_page.get("box"):
            if _draw_region_overlay(
                page, field_on_page.get("box"), w, h, "on_page",
                (1.0, 0.15, 0.15), line_main, font_size,
            ):
                drawn += 1

        if field_from_crop.get("found") and field_from_crop.get("box_on_page"):
            if _draw_region_overlay(
                page, field_from_crop.get("box_on_page"), w, h, "from_crop",
                (1.0, 0.55, 0.0), line_main, font_size,
            ):
                drawn += 1

        pix = page.get_pixmap()
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        pix.save(out_path)
        return drawn
    finally:
        doc.close()


def extract_drawing_size_field_crop_page(
    src: RasterPageSource,
    api_base_url: str,
    model_name: str,
    api_token: str,
    status_callback: Optional[Callable[[str], None]] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, str], Optional[RasterPageImage], Optional[RasterPageImage]]:
    """
    两阶段 + 整页 baseline 对比：
      1) 整页预测 title_block_region 并裁剪
      2) 在 crop 上定位图纸尺寸
      3) 整页 baseline 定位图纸尺寸（对比用）
    """
    page_1 = src.page_1based
    total_pages = src.total_pages

    def notify(msg: str) -> None:
        if status_callback:
            status_callback(msg)

    raster = source_page_to_raster(src, status_callback=notify)
    b64_page = raster.base64_uri

    title_block_region: Optional[List[float]] = None
    crop_raster: Optional[RasterPageImage] = None
    crop_meta: Optional[Dict[str, Any]] = None
    field_on_crop: Dict[str, Any] = {"found": False, "matched_label": None, "value": None, "box_crop": None, "box_on_page": None}
    field_on_page: Dict[str, Any] = {"found": False, "matched_label": None, "value": None, "box": None}

    raw_map: Dict[str, str] = {
        "title_block_region": "",
        "drawing_size_on_crop": "",
        "drawing_size_on_page": "",
    }
    errors: Dict[str, str] = {}
    total_time = 0.0
    first_latency = 0.0
    stream_timings: List[Dict[str, Any]] = []

    def _merge_metrics(m: Dict[str, Any]) -> None:
        nonlocal total_time, first_latency
        total_time += float(m.get("total_time") or 0)
        if first_latency == 0.0:
            first_latency = float(m.get("first_latency") or 0)
        sd = m.get("stream_debug")
        if isinstance(sd, dict):
            stream_timings.append(sd)

    # Step 1: title_block_region
    notify(f"第 {page_1}/{total_pages} 页 · [1/3] 预测标题栏 region（用于裁剪）…")
    try:
        d, m, raw = _vision_chat_streaming_json_object(
            [b64_page],
            build_title_block_region_only_prompt(page_1, total_pages),
            api_base_url,
            model_name,
            api_token,
            status_callback=notify,
            timing_label="title_block_region",
        )
        raw_map["title_block_region"] = raw
        title_block_region = _normalize_title_block_region(d)
        _merge_metrics(m)
    except Exception as e:
        errors["title_block_region"] = str(e)
        raw_map["title_block_region"] = getattr(e, "raw_output", "") or ""

    if title_block_region:
        crop_raster, crop_meta = crop_raster_by_norm_box(raster, title_block_region)
        if crop_raster is None:
            errors["title_block_crop"] = "title_block_region 无法裁剪为有效图像"
    else:
        errors["title_block_crop"] = "未得到 title_block_region，跳过裁剪"

    # Step 2: drawing size on crop
    if crop_raster is not None:
        notify(f"第 {page_1}/{total_pages} 页 · [2/3] 在标题栏 crop 上定位「图纸尺寸/图幅」…")
        try:
            d, m, raw = _vision_chat_streaming_json_object(
                [crop_raster.base64_uri],
                build_drawing_size_field_prompt(page_1, total_pages, coordinate_scope="crop"),
                api_base_url,
                model_name,
                api_token,
                status_callback=notify,
                timing_label="drawing_size_on_crop",
            )
            raw_map["drawing_size_on_crop"] = raw
            norm = _normalize_drawing_size_field(d)
            box_crop = norm.get("box")
            box_on_page = None
            if box_crop and crop_meta:
                box_on_page = map_crop_norm_box_to_page_norm(
                    box_crop, crop_meta, raster.width, raster.height
                )
            field_on_crop = {
                "found": norm.get("found"),
                "matched_label": norm.get("matched_label"),
                "value": norm.get("value"),
                "box_crop": box_crop,
                "box_on_page": box_on_page,
            }
            _merge_metrics(m)
        except Exception as e:
            errors["drawing_size_on_crop"] = str(e)
            raw_map["drawing_size_on_crop"] = getattr(e, "raw_output", "") or ""

    # Step 3: baseline on full page
    notify(f"第 {page_1}/{total_pages} 页 · [3/3] 整页 baseline 定位「图纸尺寸/图幅」（对比）…")
    try:
        d, m, raw = _vision_chat_streaming_json_object(
            [b64_page],
            build_drawing_size_field_prompt(page_1, total_pages, coordinate_scope="page"),
            api_base_url,
            model_name,
            api_token,
            status_callback=notify,
            timing_label="drawing_size_on_page",
        )
        raw_map["drawing_size_on_page"] = raw
        field_on_page = _normalize_drawing_size_field(d)
        _merge_metrics(m)
    except Exception as e:
        errors["drawing_size_on_page"] = str(e)
        raw_map["drawing_size_on_page"] = getattr(e, "raw_output", "") or ""

    result = {
        "title_block_region": title_block_region,
        "title_block_crop_meta": crop_meta,
        "drawing_size_on_crop": field_on_crop,
        "drawing_size_on_page": field_on_page,
    }
    metrics: Dict[str, Any] = {
        "experiment_mode": "field_drawing_size_crop",
        "total_time": total_time,
        "first_latency": first_latency,
        "page": page_1,
        "source_path": src.path,
        "is_pdf": src.is_pdf,
        "vlm_backend": _vlm_backend(),
        "stream_timings": stream_timings,
        "raster_width": raster.width,
        "raster_height": raster.height,
        "raster_dpi": TITLE_BLOCK_RASTER_DPI,
        "crop_width": crop_raster.width if crop_raster else None,
        "crop_height": crop_raster.height if crop_raster else None,
        "drawing_size_on_crop_found": field_on_crop.get("found"),
        "drawing_size_on_page_found": field_on_page.get("found"),
    }
    if errors:
        metrics["errors"] = errors

    return result, metrics, raw_map, raster, crop_raster


def save_drawing_size_crop_experiment_outputs(
    page_dir: str,
    result: Dict[str, Any],
    metrics: Dict[str, Any],
    raw_map: Dict[str, str],
    raster: Optional[RasterPageImage] = None,
    crop_raster: Optional[RasterPageImage] = None,
) -> None:
    _write_text(
        os.path.join(page_dir, "drawing_size_field.json"),
        json.dumps(result, ensure_ascii=False, indent=2),
    )
    _write_text(os.path.join(page_dir, "title_block_region_vlm_raw.txt"), raw_map.get("title_block_region") or "")
    _write_text(
        os.path.join(page_dir, "drawing_size_field_on_crop_vlm_raw.txt"),
        raw_map.get("drawing_size_on_crop") or "",
    )
    _write_text(
        os.path.join(page_dir, "drawing_size_field_on_page_vlm_raw.txt"),
        raw_map.get("drawing_size_on_page") or "",
    )

    if raster is not None:
        os.makedirs(page_dir, exist_ok=True)
        with open(os.path.join(page_dir, "page_raster.png"), "wb") as f:
            f.write(raster.png_bytes)
        metrics["page_raster"] = "page_raster.png"

    if crop_raster is not None:
        with open(os.path.join(page_dir, "title_block_crop.png"), "wb") as f:
            f.write(crop_raster.png_bytes)
        metrics["title_block_crop"] = "title_block_crop.png"

    if not SAVE_BOX_VISUALIZATION or raster is None:
        _write_text(os.path.join(page_dir, "metrics.txt"), json.dumps(metrics, ensure_ascii=False, indent=2))
        return

    field_on_page = result.get("drawing_size_on_page") or {}
    field_on_crop = result.get("drawing_size_on_crop") or {}
    tb_region = result.get("title_block_region")

    if field_on_page.get("found") and field_on_page.get("box"):
        p = os.path.join(page_dir, "drawing_size_field_box_on_page_vis.png")
        render_drawing_size_field_box_visualization(raster, field_on_page, p)
        metrics["drawing_size_field_box_on_page_vis"] = os.path.basename(p)

    if crop_raster is not None and field_on_crop.get("found") and field_on_crop.get("box_crop"):
        crop_field_vis = {
            "found": True,
            "matched_label": field_on_crop.get("matched_label"),
            "value": field_on_crop.get("value"),
            "box": field_on_crop.get("box_crop"),
        }
        p = os.path.join(page_dir, "drawing_size_field_box_on_crop_vis.png")
        render_drawing_size_field_box_visualization(crop_raster, crop_field_vis, p)
        metrics["drawing_size_field_box_on_crop_vis"] = os.path.basename(p)

    compare_path = os.path.join(page_dir, "drawing_size_field_compare_on_page_vis.png")
    drawn = render_drawing_size_compare_on_page(
        raster, field_on_page, field_on_crop, tb_region, compare_path
    )
    metrics["drawing_size_field_compare_on_page_vis"] = os.path.basename(compare_path)
    metrics["compare_boxes_drawn"] = drawn

    _write_text(os.path.join(page_dir, "metrics.txt"), json.dumps(metrics, ensure_ascii=False, indent=2))


def extract_drawing_size_field_page(
    src: RasterPageSource,
    api_base_url: str,
    model_name: str,
    api_token: str,
    status_callback: Optional[Callable[[str], None]] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any], str, Optional[RasterPageImage]]:
    """单任务：定位标题栏「图纸尺寸/图幅」字段。"""
    page_1 = src.page_1based
    total_pages = src.total_pages

    def notify(msg: str) -> None:
        if status_callback:
            status_callback(msg)

    raster = source_page_to_raster(src, status_callback=notify)
    b64 = raster.base64_uri
    field: Dict[str, Any] = {"found": False, "matched_label": None, "value": None, "box": None}
    raw_text = ""
    errors: Dict[str, str] = {}
    total_time = 0.0
    first_latency = 0.0
    stream_timings: List[Dict[str, Any]] = []

    notify(f"第 {page_1}/{total_pages} 页 · 定位标题栏「图纸尺寸/图幅」字段…")
    try:
        d, m, raw = _vision_chat_streaming_json_object(
            [b64],
            build_drawing_size_field_prompt(page_1, total_pages),
            api_base_url,
            model_name,
            api_token,
            status_callback=notify,
            timing_label="drawing_size_field",
        )
        raw_text = raw
        field = _normalize_drawing_size_field(d)
        total_time = float(m.get("total_time") or 0)
        first_latency = float(m.get("first_latency") or 0)
        sd = m.get("stream_debug")
        if isinstance(sd, dict):
            stream_timings.append(sd)
    except Exception as e:
        errors["drawing_size_field"] = str(e)
        raw_text = getattr(e, "raw_output", "") or ""

    metrics: Dict[str, Any] = {
        "experiment_mode": "field_drawing_size",
        "total_time": total_time,
        "first_latency": first_latency,
        "page": page_1,
        "source_path": src.path,
        "is_pdf": src.is_pdf,
        "vlm_backend": _vlm_backend(),
        "stream_timings": stream_timings,
        "raster_width": raster.width,
        "raster_height": raster.height,
        "raster_dpi": TITLE_BLOCK_RASTER_DPI,
        "drawing_size_field_found": field.get("found"),
    }
    if errors:
        metrics["errors"] = errors

    return {"drawing_size_field": field}, metrics, raw_text, raster


def save_drawing_size_field_outputs(
    page_dir: str,
    result: Dict[str, Any],
    metrics: Dict[str, Any],
    raw_text: str,
    raster: Optional[RasterPageImage] = None,
) -> None:
    field = result.get("drawing_size_field") or {}
    _write_text(
        os.path.join(page_dir, "drawing_size_field.json"),
        json.dumps({"drawing_size_field": field}, ensure_ascii=False, indent=2),
    )
    _write_text(os.path.join(page_dir, "drawing_size_field_vlm_raw.txt"), raw_text or "")

    if raster is not None:
        raster_path = os.path.join(page_dir, "page_raster.png")
        os.makedirs(page_dir, exist_ok=True)
        with open(raster_path, "wb") as f:
            f.write(raster.png_bytes)
        metrics["page_raster"] = os.path.basename(raster_path)

        if SAVE_BOX_VISUALIZATION and field.get("found") and field.get("box"):
            vis_path = os.path.join(page_dir, "drawing_size_field_box_vis.png")
            drawn = render_drawing_size_field_box_visualization(raster, field, vis_path)
            metrics["drawing_size_field_box_drawn"] = drawn
            metrics["drawing_size_field_box_vis"] = os.path.basename(vis_path)

    _write_text(
        os.path.join(page_dir, "metrics.txt"),
        json.dumps(metrics, ensure_ascii=False, indent=2),
    )


def _normalize_bom_rows(obj: Dict[str, Any]) -> List[Any]:
    v = obj.get("bom")
    if v is None:
        return []
    if isinstance(v, list):
        return v
    return []


def _normalize_revision_rows(obj: Dict[str, Any]) -> List[Any]:
    v = obj.get("revisions")
    if v is None:
        return []
    if isinstance(v, list):
        return v
    return []


def _normalize_technical_requirements(obj: Dict[str, Any]) -> Any:
    """返回 str 列表或 None。"""
    v = obj.get("technical_requirements")
    if v is None:
        return None
    if isinstance(v, str):
        s = v.strip()
        return [v] if s else None
    if isinstance(v, list):
        out: List[str] = []
        for x in v:
            if x is None:
                continue
            if isinstance(x, str):
                t = x.strip()
                if t:
                    out.append(x)
            elif isinstance(x, dict):
                out.append(json.dumps(x, ensure_ascii=False))
            else:
                out.append(str(x))
        return out if out else None
    return None


def wrap_page_four_regions(
    title_block: List[Any],
    bom: List[Any],
    revisions: List[Any],
    technical_requirements: Any,
    title_block_region: Optional[List[float]] = None,
    technical_requirements_region: Optional[List[float]] = None,
) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "title_block": list(title_block) if title_block else [],
        "bom": list(bom) if bom else [],
        "revisions": list(revisions) if revisions else [],
        "technical_requirements": technical_requirements,
    }
    if title_block_region is not None:
        out["title_block_region"] = title_block_region
    if technical_requirements_region is not None:
        out["technical_requirements_region"] = technical_requirements_region
    return out


def extract_drawing_page_bundle(
    src: RasterPageSource,
    api_base_url: str,
    model_name: str,
    api_token: str,
    status_callback: Optional[Callable[[str], None]] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, str], Optional[RasterPageImage]]:
    """
    单页四块：标题栏、BOM、变更栏、技术要求；均为独立 VLM JSON 调用。

    返回:
      result_dict: { title_block, title_block_region?, technical_requirements, technical_requirements_region?, ... }
      metrics: 含 errors 子任务错误、source_path、is_pdf、raster 尺寸等
      raw_texts: 各任务模型原始拼接文本，键与四块对应
      raster: 送 VLM 的光栅图（用于可视化与坐标还原）
    """
    page_1 = src.page_1based
    total_pages = src.total_pages

    def notify(msg: str) -> None:
        if status_callback:
            status_callback(msg)

    raster = source_page_to_raster(src, status_callback=notify)
    b64 = raster.base64_uri
    errors: Dict[str, str] = {}
    title_rows: List[Any] = []
    title_block_region: Optional[List[float]] = None
    technical_requirements_region: Optional[List[float]] = None
    bom_rows: List[Any] = []
    rev_rows: List[Any] = []
    tech_req: Any = None
    total_time = 0.0
    first_latency = 0.0
    raw_map: Dict[str, str] = {
        "technical_requirements": "",
        "title_block": "",
        "bom": "",
        "revisions": "",
    }
    stream_timings: List[Dict[str, Any]] = []
    skipped_vlm_tasks: List[str] = []

    if EXTRACT_TITLE_BLOCK:
        region_note = "（含整体 region）" if WITH_REGION_BOX else ""
        notify(f"第 {page_1}/{total_pages} 页 · 提取标题栏（JSON）{region_note}…")
        try:
            d, m, raw = _vision_chat_streaming_json_object(
                [b64],
                build_title_block_json_prompt(page_1, total_pages, with_region=WITH_REGION_BOX),
                api_base_url,
                model_name,
                api_token,
                status_callback=notify,
                timing_label="title_block",
            )
            raw_map["title_block"] = raw
            title_rows = _normalize_title_block_rows(d)
            if WITH_REGION_BOX:
                title_block_region = _normalize_title_block_region(d)
            total_time += float(m.get("total_time") or 0)
            first_latency = float(m.get("first_latency") or 0)
            sd = m.get("stream_debug")
            if isinstance(sd, dict):
                stream_timings.append(sd)
        except Exception as e:
            errors["title_block"] = str(e)
            raw_map["title_block"] = getattr(e, "raw_output", "") or ""
    else:
        notify(f"第 {page_1}/{total_pages} 页 · 提取标题栏（JSON）…（已跳过，EXTRACT_TITLE_BLOCK=False）")
        skipped_vlm_tasks.append("title_block")

    if EXTRACT_BOM:
        notify(f"第 {page_1}/{total_pages} 页 · 提取明细表 BOM（JSON）…")
        try:
            d, m, raw = _vision_chat_streaming_json_object(
                [b64],
                build_bom_json_prompt(page_1, total_pages),
                api_base_url,
                model_name,
                api_token,
                status_callback=notify,
                timing_label="bom",
            )
            raw_map["bom"] = raw
            bom_rows = _normalize_bom_rows(d)
            total_time += float(m.get("total_time") or 0)
            sd = m.get("stream_debug")
            if isinstance(sd, dict):
                stream_timings.append(sd)
        except Exception as e:
            errors["bom"] = str(e)
            raw_map["bom"] = getattr(e, "raw_output", "") or ""
    else:
        notify(f"第 {page_1}/{total_pages} 页 · 提取明细表 BOM（JSON）…（已跳过，EXTRACT_BOM=False）")
        skipped_vlm_tasks.append("bom")

    if EXTRACT_REVISIONS:
        notify(f"第 {page_1}/{total_pages} 页 · 提取变更栏（JSON）…")
        try:
            d, m, raw = _vision_chat_streaming_json_object(
                [b64],
                build_revisions_json_prompt(page_1, total_pages),
                api_base_url,
                model_name,
                api_token,
                status_callback=notify,
                timing_label="revisions",
            )
            raw_map["revisions"] = raw
            rev_rows = _normalize_revision_rows(d)
            total_time += float(m.get("total_time") or 0)
            sd = m.get("stream_debug")
            if isinstance(sd, dict):
                stream_timings.append(sd)
        except Exception as e:
            errors["revisions"] = str(e)
            raw_map["revisions"] = getattr(e, "raw_output", "") or ""
    else:
        notify(f"第 {page_1}/{total_pages} 页 · 提取变更栏（JSON）…（已跳过，EXTRACT_REVISIONS=False）")
        skipped_vlm_tasks.append("revisions")

    if EXTRACT_TECHNICAL_REQUIREMENTS:
        region_note = "（含整体 region）" if WITH_REGION_BOX else ""
        notify(f"第 {page_1}/{total_pages} 页 · 提取技术要求（JSON）{region_note}…")
        try:
            d, m, raw = _vision_chat_streaming_json_object(
                [b64],
                build_technical_requirements_json_prompt(page_1, total_pages, with_region=WITH_REGION_BOX),
                api_base_url,
                model_name,
                api_token,
                status_callback=notify,
                timing_label="technical_requirements",
            )
            raw_map["technical_requirements"] = raw
            tech_req = _normalize_technical_requirements(d)
            if WITH_REGION_BOX:
                technical_requirements_region = _normalize_technical_requirements_region(d)
            total_time += float(m.get("total_time") or 0)
            sd = m.get("stream_debug")
            if isinstance(sd, dict):
                stream_timings.append(sd)
        except Exception as e:
            errors["technical_requirements"] = str(e)
            tech_req = None
            raw_map["technical_requirements"] = getattr(e, "raw_output", "") or ""
    else:
        notify(f"第 {page_1}/{total_pages} 页 · 提取技术要求（JSON）…（已跳过，EXTRACT_TECHNICAL_REQUIREMENTS=False）")
        skipped_vlm_tasks.append("technical_requirements")

    metrics: Dict[str, Any] = {
        "total_time": total_time,
        "first_latency": first_latency,
        "speed": 0,
        "page": page_1,
        "source_path": src.path,
        "is_pdf": src.is_pdf,
        "vlm_backend": _vlm_backend(),
        "stream_timings": stream_timings,
        "raster_width": raster.width,
        "raster_height": raster.height,
        "raster_dpi": TITLE_BLOCK_RASTER_DPI,
        "with_region_box": WITH_REGION_BOX,
    }
    if skipped_vlm_tasks:
        metrics["skipped_vlm_tasks"] = skipped_vlm_tasks
    if errors:
        metrics["errors"] = errors

    return (
        wrap_page_four_regions(
            title_rows,
            bom_rows,
            rev_rows,
            tech_req,
            title_block_region=title_block_region if WITH_REGION_BOX else None,
            technical_requirements_region=technical_requirements_region if WITH_REGION_BOX else None,
        ),
        metrics,
        raw_map,
        raster,
    )


def _write_text(path: str, content: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


def save_page_outputs(
    page_dir: str,
    bundle: Dict[str, Any],
    metrics: Dict[str, Any],
    raw_texts: Dict[str, str],
    raster: Optional[RasterPageImage] = None,
) -> None:
    """每块：解析结果 *.json + 模型原生输出 *_vlm_raw.txt；metrics.txt 记录耗时与错误。"""
    tb = bundle.get("title_block") or []
    tb_region = bundle.get("title_block_region")
    tech = bundle.get("technical_requirements")
    tech_region = bundle.get("technical_requirements_region")
    bom = bundle.get("bom") or []
    rev = bundle.get("revisions") or []

    title_payload: Dict[str, Any] = {"title_block": tb}
    if tb_region is not None:
        title_payload["title_block_region"] = tb_region
    _write_text(
        os.path.join(page_dir, "title_block.json"),
        json.dumps(title_payload, ensure_ascii=False, indent=2),
    )
    _write_text(os.path.join(page_dir, "title_block_vlm_raw.txt"), raw_texts.get("title_block") or "")

    tech_payload: Dict[str, Any] = {"technical_requirements": tech}
    if tech_region is not None:
        tech_payload["technical_requirements_region"] = tech_region
    _write_text(
        os.path.join(page_dir, "technical_requirements.json"),
        json.dumps(tech_payload, ensure_ascii=False, indent=2),
    )
    _write_text(
        os.path.join(page_dir, "technical_requirements_vlm_raw.txt"),
        raw_texts.get("technical_requirements") or "",
    )

    if raster is not None:
        raster_path = os.path.join(page_dir, "page_raster.png")
        os.makedirs(page_dir, exist_ok=True)
        with open(raster_path, "wb") as f:
            f.write(raster.png_bytes)
        if SAVE_BOX_VISUALIZATION and WITH_REGION_BOX:
            vis_path = os.path.join(page_dir, "all_regions_boxes_vis.png")
            box_count = render_regions_box_visualization(
                raster,
                tb_region if isinstance(tb_region, list) else None,
                tech_region if isinstance(tech_region, list) else None,
                vis_path,
            )
            metrics["regions_boxes_drawn"] = box_count
            metrics["all_regions_boxes_vis"] = os.path.basename(vis_path)
            metrics["page_raster"] = os.path.basename(raster_path)

    _write_text(
        os.path.join(page_dir, "bom.json"),
        json.dumps({"bom": bom}, ensure_ascii=False, indent=2),
    )
    _write_text(os.path.join(page_dir, "bom_vlm_raw.txt"), raw_texts.get("bom") or "")

    _write_text(
        os.path.join(page_dir, "revisions.json"),
        json.dumps({"revisions": rev}, ensure_ascii=False, indent=2),
    )
    _write_text(os.path.join(page_dir, "revisions_vlm_raw.txt"), raw_texts.get("revisions") or "")

    _write_text(
        os.path.join(page_dir, "metrics.txt"),
        json.dumps(metrics, ensure_ascii=False, indent=2),
    )


def _parse_pages_arg(pages_arg: Optional[str], total: int) -> List[int]:
    """返回 0-based 页索引列表。pages_arg 形如 '1,3-5' 表示第 1、3、4、5 页（1-based）。"""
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


def collect_raster_page_sources(
    input_path: str, pages_arg: Optional[str]
) -> List[RasterPageSource]:
    """
    将输入路径展开为 RasterPageSource 列表。
    - 文件 + PDF：按 --pages 过滤页（默认全部页）。
    - 文件 + 图像：单页，忽略 --pages。
    - 目录：仅扫描顶层文件，按文件名排序；PDF 逐页展开，图像各为 1 页；--pages 作用于目录内每个 PDF。
    """
    ap = os.path.abspath(os.path.expanduser(input_path.strip()))
    if not os.path.exists(ap):
        raise FileNotFoundError(f"路径不存在: {ap}")

    out: List[RasterPageSource] = []

    def add_pdf_pages(pdf_path: str) -> None:
        total = pdf_get_page_count(pdf_path)
        indices = _parse_pages_arg(pages_arg, total)
        for i in indices:
            out.append(
                RasterPageSource(
                    path=pdf_path,
                    page_index_0=i,
                    total_pages=total,
                    is_pdf=True,
                )
            )

    if os.path.isfile(ap):
        if _is_pdf_path(ap):
            add_pdf_pages(ap)
        elif _is_image_path(ap):
            if pages_arg and str(pages_arg).strip():
                _log("提示：输入为单张图像，已忽略 --pages。")
            out.append(
                RasterPageSource(path=ap, page_index_0=0, total_pages=1, is_pdf=False)
            )
        else:
            raise ValueError(
                f"不支持的文件类型: {ap}（仅支持 .pdf 或图像 {sorted(IMAGE_EXTENSIONS)}）"
            )
        return out

    if os.path.isdir(ap):
        names = sorted(os.listdir(ap))
        for name in names:
            fp = os.path.join(ap, name)
            if not os.path.isfile(fp):
                continue
            if _is_pdf_path(fp):
                add_pdf_pages(fp)
            elif _is_image_path(fp):
                out.append(
                    RasterPageSource(path=fp, page_index_0=0, total_pages=1, is_pdf=False)
                )
            else:
                _log(f"跳过（非 PDF/图像）: {name}")
        return out

    raise ValueError(f"不是文件或目录: {ap}")


def output_item_dir_name(seq: int, src: RasterPageSource) -> str:
    """任务内子目录名：序号 + 来源文件 stem + 页信息。"""
    stem = _sanitize_dir_name(os.path.splitext(os.path.basename(src.path))[0])
    if src.is_pdf:
        return f"{seq:04d}_{stem}_p{src.page_1based:03d}of{src.total_pages:03d}"
    return f"{seq:04d}_{stem}_image"


def job_dir_basename_from_input(input_path: str) -> str:
    """用于输出根下任务文件夹名称（不含时间戳）。"""
    ap = os.path.abspath(os.path.expanduser(input_path.strip()))
    if os.path.isdir(ap):
        return os.path.basename(ap.rstrip(os.sep)) or "folder_batch"
    if os.path.isfile(ap):
        return os.path.splitext(os.path.basename(ap))[0]
    return "job"


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(
        description="图纸：标题栏、BOM、变更栏、技术要求（JSON）；输入可为 PDF / 图像 / 目录，VLM 结果写入目录。"
    )
    p.add_argument(
        "input",
        nargs="?",
        default=None,
        help="输入路径：单个 PDF、单个图像，或包含 PDF/图像的文件夹（与 DEFAULT_INPUT_PATH 二选一）",
    )
    p.add_argument("-o", "--output", default=None, help="输出根目录（默认取环境变量 VLM_OUTPUT_DIR）")
    p.add_argument(
        "--pages",
        default=None,
        help="仅处理 PDF 的指定页（1-based），如 1,3-5；对目录内每个 PDF 生效；纯图像输入会忽略此项",
    )
    args = p.parse_args(argv)

    raw_in = (args.input or DEFAULT_INPUT_PATH or "").strip()
    if not raw_in:
        print(
            "请指定输入路径：命令行传入，或在脚本中设置 DEFAULT_INPUT_PATH。",
            file=sys.stderr,
        )
        return 1

    try:
        sources = collect_raster_page_sources(raw_in, args.pages)
    except (FileNotFoundError, ValueError) as e:
        print(str(e), file=sys.stderr)
        return 1

    if not sources:
        print("未找到可处理的 PDF 或图像（目录为空或无可识别扩展名）。", file=sys.stderr)
        return 1

    backend = _vlm_backend()
    if backend == "ollama":
        api_base = _default_ollama_host()
        model = _ollama_model_name()
        token = ""
    else:
        api_base = _default_api_base()
        model = _default_model()
        try:
            token = _resolve_api_token()
        except SystemExit as e:
            print(str(e), file=sys.stderr)
            return 2

    out_root = os.path.abspath(args.output or _default_output_dir())
    job_stem = _sanitize_dir_name(job_dir_basename_from_input(raw_in))
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    job_dir = os.path.join(out_root, f"{job_stem}_{stamp}")
    os.makedirs(job_dir, exist_ok=True)

    meta = {
        "input_path_resolved": os.path.abspath(os.path.expanduser(raw_in)),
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
        "vlm_backend": backend,
        "model": model,
        "job_dir": job_dir,
        "pages_filter": args.pages,
        "experiment_mode": EXPERIMENT_MODE,
        "with_region_box": WITH_REGION_BOX,
        "save_box_visualization": SAVE_BOX_VISUALIZATION,
        "title_block_raster_dpi": TITLE_BLOCK_RASTER_DPI,
        "extract_title_block": EXTRACT_TITLE_BLOCK,
        "extract_technical_requirements": EXTRACT_TECHNICAL_REQUIREMENTS,
    }
    if backend == "ollama":
        meta["ollama_host"] = api_base
    else:
        meta["openai_compatible_base_url"] = api_base
    _write_text(os.path.join(job_dir, "run_meta.txt"), json.dumps(meta, ensure_ascii=False, indent=2))

    _log(f"输出目录: {job_dir}")
    _log(f"实验模式: {EXPERIMENT_MODE} · 后端: {backend} · 模型: {model} · 共 {len(sources)} 个处理单元。")

    for seq, src in enumerate(sources, start=1):
        seg = output_item_dir_name(seq, src)
        page_dir = os.path.join(job_dir, seg)
        os.makedirs(page_dir, exist_ok=True)
        _log(f"--- [{seq}/{len(sources)}] {src.label()} ---")

        def cb(msg: str, _lbl: str = src.label()) -> None:
            _log(f"  [{_lbl}] {msg}")

        if EXPERIMENT_MODE == "title_block_crop_three_regions":
            result, metrics, raw_map, raster, crop_raster = extract_title_block_crop_three_regions_page(
                src, api_base, model, token, status_callback=cb
            )
            save_title_block_crop_three_regions_outputs(
                page_dir, result, metrics, raw_map, raster=raster, crop_raster=crop_raster
            )
            errs = metrics.get("errors") if isinstance(metrics, dict) else None
            if isinstance(errs, dict) and errs:
                for ek, ev in errs.items():
                    print(f"  [子任务失败 · {ek}] {ev}", flush=True)
            if SAVE_BOX_VISUALIZATION:
                for key, label in (
                    ("title_block_three_regions_on_crop_vis", "crop 三块 region"),
                    ("title_block_three_regions_on_page_vis", "整页映射"),
                ):
                    vis_name = metrics.get(key) if isinstance(metrics, dict) else None
                    if vis_name:
                        _log(f"  可视化[{label}]: {os.path.join(page_dir, vis_name)}")
            found_n = metrics.get("three_regions_found_count") if isinstance(metrics, dict) else 0
            _log(f"  识别到 {found_n}/3 块合并 region")
            _log(f"  已写入: {page_dir}")
            continue

        if EXPERIMENT_MODE == "field_drawing_size_crop":
            result, metrics, raw_map, raster, crop_raster = extract_drawing_size_field_crop_page(
                src, api_base, model, token, status_callback=cb
            )
            save_drawing_size_crop_experiment_outputs(
                page_dir, result, metrics, raw_map, raster=raster, crop_raster=crop_raster
            )
            errs = metrics.get("errors") if isinstance(metrics, dict) else None
            if isinstance(errs, dict) and errs:
                for ek, ev in errs.items():
                    print(f"  [子任务失败 · {ek}] {ev}", flush=True)
            if SAVE_BOX_VISUALIZATION and raster is not None:
                for key, label in (
                    ("drawing_size_field_box_on_crop_vis", "crop 预测"),
                    ("drawing_size_field_box_on_page_vis", "整页 baseline"),
                    ("drawing_size_field_compare_on_page_vis", "整页对比"),
                ):
                    vis_name = metrics.get(key) if isinstance(metrics, dict) else None
                    if vis_name:
                        _log(f"  可视化[{label}]: {os.path.join(page_dir, vis_name)}")
            _log(f"  已写入: {page_dir}")
            continue

        if EXPERIMENT_MODE == "field_drawing_size":
            result, metrics, raw_text, raster = extract_drawing_size_field_page(
                src, api_base, model, token, status_callback=cb
            )
            save_drawing_size_field_outputs(page_dir, result, metrics, raw_text, raster=raster)
            errs = metrics.get("errors") if isinstance(metrics, dict) else None
            if isinstance(errs, dict) and errs:
                for ek, ev in errs.items():
                    print(f"  [子任务失败 · {ek}] {ev}", flush=True)
            if SAVE_BOX_VISUALIZATION and raster is not None:
                vis_name = metrics.get("drawing_size_field_box_vis") if isinstance(metrics, dict) else None
                drawn = metrics.get("drawing_size_field_box_drawn") if isinstance(metrics, dict) else None
                found = metrics.get("drawing_size_field_found") if isinstance(metrics, dict) else None
                if vis_name:
                    _log(f"  可视化: {os.path.join(page_dir, vis_name)}（预测框 {drawn} 个）")
                elif not found:
                    _log("  未找到「图纸尺寸/图幅」字段，未生成可视化框")
            _log(f"  已写入: {page_dir}")
            continue

        bundle, metrics, raw_texts, raster = extract_drawing_page_bundle(
            src, api_base, model, token, status_callback=cb
        )
        save_page_outputs(page_dir, bundle, metrics, raw_texts, raster=raster)
        errs = metrics.get("errors") if isinstance(metrics, dict) else None
        if isinstance(errs, dict) and errs:
            for ek, ev in errs.items():
                print(f"  [子任务失败 · {ek}] {ev}", flush=True)
        if SAVE_BOX_VISUALIZATION and WITH_REGION_BOX and raster is not None:
            vis_name = metrics.get("all_regions_boxes_vis") if isinstance(metrics, dict) else None
            drawn = metrics.get("regions_boxes_drawn") if isinstance(metrics, dict) else None
            if vis_name:
                _log(f"  可视化: {os.path.join(page_dir, vis_name)}（区域框 {drawn} 个）")
        _log(f"  已写入: {page_dir}")

    _log("全部完成。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
