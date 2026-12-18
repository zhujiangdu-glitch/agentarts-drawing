"""从环境变量读取模型地址和密钥。本地可放在同目录 .env。"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

_DIR = Path(__file__).resolve().parent
_PIPELINE_ALL = _DIR.parent / "drawing-intelligence" / "pipeline_all"
if _PIPELINE_ALL.is_dir():
    _pipeline_text = str(_PIPELINE_ALL)
    if _pipeline_text not in sys.path:
        sys.path.insert(0, _pipeline_text)

try:
    from dotenv import load_dotenv

    load_dotenv(_DIR / ".env")
except ImportError:
    pass


def _secret(raw: str) -> str:
    """密钥只保留本身。是否加 Bearer 由访问方式决定。"""
    text = raw.strip()
    if text.lower().startswith("bearer "):
        return text[7:].strip()
    return text


def _fill(name: str, value: str) -> None:
    if value and not (os.environ.get(name) or "").strip():
        os.environ[name] = value


def _origin(url: str) -> str:
    parts = urlsplit(url.strip())
    if not parts.scheme or not parts.netloc:
        return ""
    return f"{parts.scheme}://{parts.netloc}"


for _key in ("VLM_API_TOKEN", "DIMENSION_VLM_API_TOKEN", "MODEL_API_KEY", "COMPUTE_API_KEY"):
    _value = _secret(os.getenv(_key, ""))
    if _value:
        os.environ[_key] = _value

_fill("DIMENSION_VLM_API_TOKEN", os.getenv("VLM_API_TOKEN", ""))
_fill("VLM_ACCESS", "direct")
_fill("DIMENSION_VLM_ACCESS", os.getenv("VLM_ACCESS", "direct"))
_fill("MODEL_ACCESS", "direct")
_fill("COMPUTE_ACCESS", "direct")
_fill("VLM_API_KEY_HEADER", "Authorization")
_fill("DIMENSION_VLM_API_KEY_HEADER", os.getenv("VLM_API_KEY_HEADER", "Authorization"))
_fill("MODEL_API_KEY_HEADER", "Authorization")
_fill("COMPUTE_API_KEY_HEADER", "Authorization")

_layout_origin = _origin(os.getenv("DRAWING_LAYOUT_URL", ""))
_fill("AI_MODEL_SERVICE_URL", _layout_origin)
_fill("LAYOUT_API_BASE_URL", _layout_origin)
