"""VLM 识别模块。

职责：
    封装视觉语言模型（VLM）的 HTTP 调用、响应解析与输出规整，将特殊符号裁剪图
    识别为结构化 JSON。

在 pipeline 中的位置：
    版面检测 → 特殊符号检测（裁剪）→ **VLM 识别**（与 OCR 并行）→ 结果合并导出
"""

from .parser import normalize_vlm_output

try:
    from .client import VlmClient, VlmResult
except ImportError:
    VlmClient = None  # type: ignore[misc, assignment]
    VlmResult = None  # type: ignore[misc, assignment]

__all__ = ["VlmClient", "VlmResult", "normalize_vlm_output"]
