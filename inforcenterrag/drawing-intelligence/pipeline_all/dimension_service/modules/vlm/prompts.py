# -*- coding: utf-8 -*-
"""VLM 用户消息（user_text / 多模态 content）组装。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

_DEFAULT_USER_PROMPT_PREFIX = (
    "【前置提示】初步检测算法猜测该局部图可能是：「{class_label}」(置信度 {confidence:.3f})。\n"
    "注意：初步算法可能发生误检！请你作为高级裁判，务必严格执行下方的【类别核验】。"
    "若发现不符合该类别的核心特征，请坚决否定它并输出：无"
)

_DEFAULT_USER_PROMPT_SEPARATOR = "\n\n--------------------\n\n"

_CROP_IMAGE_CAPTION = "【待测切片】请识别以下裁剪图："


@dataclass(frozen=True)
class VlmPromptReferenceImage:
    """某类别 VLM 提示中附带的参考图。"""

    path: Path
    caption: str = ""


def build_vlm_user_text(
    *,
    class_name: str,
    confidence: float,
    task_text: str,
    prefix_template: str,
    prefix_separator: str,
    class_name_labels: Mapping[str, str],
) -> str:
    """组装发给 VLM 的 user 文本（前置提示 + 类别任务 prompt）。"""
    label = str(class_name_labels.get(class_name) or class_name or "").strip() or class_name
    prefix_body = (prefix_template or _DEFAULT_USER_PROMPT_PREFIX).strip()
    prefix = prefix_body.format(class_label=label, confidence=float(confidence))
    sep = prefix_separator if prefix_separator is not None else _DEFAULT_USER_PROMPT_SEPARATOR
    return f"{prefix.rstrip()}{sep}{task_text}"


def build_vlm_user_message_content(
    *,
    user_text: str,
    crop_image_url: str,
    reference_images: Sequence[VlmPromptReferenceImage] = (),
    encode_reference_image: Optional[Callable[[Path], str]] = None,
    crop_image_caption: str = _CROP_IMAGE_CAPTION,
) -> List[Dict[str, Any]]:
    """组装 OpenAI 兼容多模态 user content：文本 → 参考图 → 待测切片。"""
    parts: List[Dict[str, Any]] = [{"type": "text", "text": user_text}]

    encoder = encode_reference_image
    for ref in reference_images:
        caption = (ref.caption or "").strip()
        if caption:
            parts.append({"type": "text", "text": caption})
        if encoder is None:
            raise ValueError("配置了 prompt_reference_images 但未提供 encode_reference_image")
        parts.append(
            {
                "type": "image_url",
                "image_url": {"url": encoder(ref.path)},
            }
        )

    if reference_images:
        parts.append({"type": "text", "text": crop_image_caption})
    parts.append({"type": "image_url", "image_url": {"url": crop_image_url}})
    return parts
