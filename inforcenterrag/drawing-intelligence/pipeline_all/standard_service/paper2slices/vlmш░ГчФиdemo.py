"""
VLM（视觉语言模型）调用示例 —— 从 pdf2md.py 提取的独立 Demo。

用法：
    export VLM_API_BASE_URL="http://ai.hoteamsoft.com:8801/v1"
    export VLM_MODEL_NAME="Qwen3.5-35B-A3B"
    export VLM_API_KEY="sk-xxx"          # 可带或不带 Bearer 前缀

    python vlm调用demo.py --image ./path/to/crop.jpg --type image
    python vlm调用demo.py --image a.jpg --image b.png --type chart --workers 2
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from logging import getLogger
from pathlib import Path
from typing import Any, Callable

import requests

logger = getLogger(__name__)

# 文档页面分类（用于 PaddleOCR-VL 前筛：跳过目录/扉页/附录等非正文页）
PAGE_CLASSIFY_PROMPT = (
    "你是文档页面分类专家。请根据该 PDF 单页截图判断页面类型。\n"
    "类型说明：\n"
    "- body：正文页（章节正文、含段落/公式/图/表的正文内容）\n"
    "- toc：目录页（章节目录列表、点线引导符）\n"
    "- cover：封面/扉页/书名页\n"
    "- appendix：附录页\n"
    "- preface：前言/序言/摘要/引言（独立成页、非章节正文）\n"
    "- blank：空白或几乎空白\n"
    "- other：版权页、致谢、广告、封底等非正文页\n\n"
    "仅输出一行 JSON，不要其它文字：\n"
    '{"category":"body|toc|cover|appendix|preface|blank|other","skip_parse":true|false,"reason":"不超过30字"}'
    "\n规则：category 为 body 时 skip_parse 必须为 false；其余类型 skip_parse 必须为 true。"
)

SKIP_PARSE_CATEGORIES = frozenset({
    "toc", "cover", "appendix", "preface", "blank", "other",
})

# ========== VLM 通用多模态元素检索 Prompt（与 pdf2md.py 一致）==========
VLM_PROMPTS = {
    "table": (
        "你是一个专门为知识库生成检索索引的专家。这是一个表格。请提取其核心结构化信息。"
        "要求：总字数严格控制在100字以内，直接输出一段连贯的纯文本摘要。【警告】绝不能输出序号，禁止使用'表格主题'、'属性字段'等小标题，拒绝'本表格展示了'等废话，禁止罗列具体数值。"
        "摘要内容必须融合涵盖以下信息：表格说明的核心对象、所有的表头列名与属性字段、主要的行名称或实体分类。"
    ),
    "chart": (
        "你是一个专门为知识库生成检索索引的专家。这是一个数据图表。请提取其核心变量与数据特征。"
        "要求：总字数严格控制在100字以内，直接输出一段连贯的纯文本摘要。【警告】绝不能输出序号，禁止使用'图表主题'、'维度'等小标题，拒绝包含任何修饰性废话。"
        "摘要内容必须融合涵盖以下信息：图表分析的核心对象、横纵轴标签及图例包含的分类、最显著的数据分布特征或极值演变趋势。"
    ),
    "image": (
        "你是一个专门为知识库生成检索索引的专家。这是一张图像（如结构图、示意图或照片）。请提取其核心视觉特征。"
        "要求：总字数严格控制在100字以内，直接输出一段连贯的纯文本摘要。【警告】绝不能输出序号，禁止使用'核心主题'、'视觉主体'等小标题，拒绝包含解释性废话。"
        "摘要内容必须融合涵盖以下信息：图片的核心描绘对象、最重要的结构部位或标识文字、这些主体之间的空间/逻辑关系或物理状态。"
    ),
}

VLM_FAILURE_PLACEHOLDER = "** [VLM分析失败] ** 调用VLM进行图表分析失败而产生的占位文本。"


def _vlm_config() -> tuple[str, str, str]:
    """读取 VLM 服务配置（环境变量优先，与 pdf2md.py 默认值一致）。"""
    api_base = os.environ.get("VLM_API_BASE_URL", "http://ai.hoteamsoft.com:8801/v1").rstrip("/")
    model_name = os.environ.get("VLM_MODEL_NAME", "Qwen3.5-35B-A3B")
    # 与 pdf2md.py 保持一致；生产环境请用 export VLM_API_KEY=... 覆盖
    default_key = "Bearer sk-wy16XoNFyYTWYMN8g0Pxwvi7R58uirdARYroXFBls3giq0GN"
    raw_key = os.environ.get("VLM_API_KEY", default_key)
    if raw_key and not raw_key.lower().startswith("bearer "):
        token = f"Bearer {raw_key}"
    else:
        token = raw_key
    return api_base, model_name, token


def _image_to_data_uri(image_path: str | Path) -> str:
    """将本地图片编码为 OpenAI 兼容的 data URI。"""
    path = Path(image_path)
    ext = path.suffix.lower()
    mime = "image/png" if ext == ".png" else "image/jpeg"
    data = base64.b64encode(path.read_bytes()).decode("utf-8")
    return f"data:{mime};base64,{data}"


def call_vlm_with_prompt(
    prompt: str,
    image_path: str | Path,
    *,
    timeout: int = 120,
) -> str:
    """使用自定义文本 Prompt 调用 VLM 分析单张图片。"""
    api_base, model_name, token = _vlm_config()
    api_url = f"{api_base}/chat/completions"
    base64_uri = _image_to_data_uri(image_path)

    payload = {
        "model": model_name,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": base64_uri}},
            ],
        }],
        "max_tokens": 512,
        "top_p": 0.8,
        "temperature": 0.2,
        "chat_template_kwargs": {"enable_thinking": False},
        "enable_thinking": False,
    }
    headers = {"Authorization": token, "Content-Type": "application/json"}

    try:
        response = requests.post(api_url, json=payload, headers=headers, timeout=timeout)
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"]
    except requests.HTTPError as e:
        status = e.response.status_code if e.response is not None else "?"
        logger.warning("[VLM 调用失败] image=%s status=%s", image_path, status)
        return VLM_FAILURE_PLACEHOLDER
    except Exception as e:
        logger.warning("[VLM 调用失败] image=%s err=%s", image_path, e)
        return VLM_FAILURE_PLACEHOLDER


def _parse_json_from_vlm_text(text: str) -> dict[str, Any] | None:
    """从 VLM 回复中提取 JSON 对象。"""
    text = (text or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    match = re.search(r"\{[^{}]*\}", text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
    return None


def classify_document_page(
    image_path: str | Path,
    *,
    page_index: int | None = None,
    timeout: int = 120,
) -> dict[str, Any]:
    """
    判断 PDF 单页是否应跳过 PaddleOCR-VL 解析。

    :return: {page_index, category, skip_parse, reason, raw}
    """
    raw = call_vlm_with_prompt(PAGE_CLASSIFY_PROMPT, image_path, timeout=timeout)
    if raw == VLM_FAILURE_PLACEHOLDER:
        return {
            "page_index": page_index,
            "category": "body",
            "skip_parse": False,
            "reason": "VLM 调用失败，默认按正文解析",
            "vlm_failed": True,
            "raw": raw,
        }

    parsed = _parse_json_from_vlm_text(raw)

    category = "body"
    skip_parse = False
    reason = ""

    if parsed:
        category = str(parsed.get("category", "body")).lower().strip()
        skip_parse = bool(parsed.get("skip_parse", category in SKIP_PARSE_CATEGORIES))
        reason = str(parsed.get("reason", "")).strip()
    else:
        reason = "VLM 返回无法解析，默认按正文处理"
        logger.warning("页面分类 JSON 解析失败 page=%s raw=%s", page_index, raw[:200])

    if category in SKIP_PARSE_CATEGORIES:
        skip_parse = True
    elif category == "body":
        skip_parse = False
    else:
        skip_parse = True
        category = category or "other"

    return {
        "page_index": page_index,
        "category": category,
        "skip_parse": skip_parse,
        "reason": reason,
        "vlm_failed": False,
        "raw": raw,
    }


def classify_document_pages_batch(
    page_images: list[tuple[int, str | Path]],
    *,
    max_workers: int = 4,
    timeout: int = 120,
    on_page_done: Callable[[int, int, dict[str, Any]], None] | None = None,
) -> list[dict[str, Any]]:
    """并发批量页面分类。page_images: [(page_index, image_path), ...]"""
    total = len(page_images)
    tasks = [
        {
            "task_id": str(page_idx),
            "label": "page_classify",
            "crop_path": str(path),
            "page_index": page_idx,
        }
        for page_idx, path in page_images
    ]
    results_by_id: dict[str, dict[str, Any]] = {}
    done_count = 0

    def _worker(task: dict) -> tuple[str, dict[str, Any]]:
        info = classify_document_page(
            task["crop_path"],
            page_index=task["page_index"],
            timeout=timeout,
        )
        return task["task_id"], info

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = [executor.submit(_worker, t) for t in tasks]
        for future in as_completed(futures):
            task_id, info = future.result()
            results_by_id[task_id] = info
            done_count += 1
            if on_page_done is not None:
                on_page_done(done_count, total, info)

    return [results_by_id[str(idx)] for idx, _ in page_images]


def call_qwen_vlm(ele_type: str, image_path: str | Path, *, timeout: int = 120) -> str:
    """
    调用 Qwen-VL（OpenAI Chat Completions 兼容接口）分析单张图片。

    :param ele_type: 元素类型，对应 VLM_PROMPTS 的 key：table / chart / image
    :param image_path: 本地裁剪图路径
    :return: 模型返回的摘要文本；失败时返回占位字符串
    """
    prompt = VLM_PROMPTS.get(ele_type, VLM_PROMPTS["image"])
    return call_vlm_with_prompt(prompt, image_path, timeout=timeout)


def call_qwen_vlm_batch(
    tasks: list[dict],
    *,
    max_workers: int = 4,
    timeout: int = 120,
) -> dict[str, str]:
    """
    并发批量调用 VLM（与 pdf2md.py 中 vlm_worker + ThreadPoolExecutor 逻辑一致）。

    :param tasks: 任务列表，每项需包含 task_id、label、crop_path
    :return: {task_id: summary}
    """
    results: dict[str, str] = {}

    def _worker(task: dict) -> tuple[str, str]:
        summary = call_qwen_vlm(task["label"], task["crop_path"], timeout=timeout)
        logger.debug(
            "[VLM Worker] 任务 %s %s 完成，输出: %s",
            task["task_id"],
            task["crop_path"],
            summary,
        )
        return task["task_id"], summary or ""

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = [executor.submit(_worker, t) for t in tasks]
        for future in as_completed(futures):
            task_id, summary = future.result()
            results[task_id] = summary

    return results


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="VLM 单图/批量调用 Demo")
    parser.add_argument(
        "--image",
        action="append",
        required=True,
        help="待分析图片路径，可重复传入多张",
    )
    parser.add_argument(
        "--type",
        default="image",
        choices=["image", "chart", "table"],
        help="元素类型，决定使用的 Prompt（默认 image）",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=1,
        help="并发数；>1 时走批量接口（默认 1，单张顺序调用）",
    )
    return parser.parse_args()


def main() -> None:
    logging = __import__("logging")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    args = _parse_args()
    images = [str(Path(p).resolve()) for p in args.image]

    for img in images:
        if not Path(img).is_file():
            raise FileNotFoundError(f"图片不存在: {img}")

    if args.workers > 1 and len(images) > 1:
        tasks = [
            {"task_id": f"demo_{i}", "label": args.type, "crop_path": img}
            for i, img in enumerate(images)
        ]
        logger.info("开始并发处理 %d 个 VLM 任务（workers=%d）...", len(tasks), args.workers)
        results = call_qwen_vlm_batch(tasks, max_workers=args.workers)
        for task_id, summary in results.items():
            print(f"\n=== {task_id} ===\n{summary}")
    else:
        for i, img in enumerate(images):
            logger.info("分析 [%d/%d] %s (type=%s)", i + 1, len(images), img, args.type)
            summary = call_qwen_vlm(args.type, img)
            print(f"\n=== {img} ===\n{summary}")


if __name__ == "__main__":
    main()
