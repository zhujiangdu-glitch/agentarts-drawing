"""统一将 PaddleX / PaddleOCR 官方模型落盘到 pipeline_all/models_cache。

默认启用（models_cache.enabled=true / MODELS_CACHE_ENABLED=1）。
须在首次 import paddle / paddleocr 之前调用 apply_models_cache()。

范围说明：
- 覆盖：PaddleOCR、PaddleX LayoutDetection 等写入 $HOME/.paddlex 的官方包
- 不自动覆盖：Ultralytics、HuggingFace、torch.hub、自研 .pt 等
  （自研权重见同级 ai-model-service/model_weights）
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

_APPLIED = False
_CACHE_DIR = Path(__file__).resolve().parent


def _read_enabled_from_shared() -> Optional[bool]:
    try:
        import yaml
    except Exception:
        return None
    shared = _CACHE_DIR.parent / "config" / "shared.yaml"
    if not shared.is_file():
        return None
    try:
        data = yaml.safe_load(shared.read_text(encoding="utf-8")) or {}
        mc = data.get("models_cache")
        if isinstance(mc, dict) and "enabled" in mc:
            return bool(mc["enabled"])
    except Exception:
        return None
    return None


def models_cache_enabled() -> bool:
    """环境变量优先，其次 shared.yaml，默认 True。"""
    env = os.environ.get("MODELS_CACHE_ENABLED", "").strip().lower()
    if env in ("0", "false", "no", "off"):
        return False
    if env in ("1", "true", "yes", "on"):
        return True
    cfg = _read_enabled_from_shared()
    if cfg is not None:
        return cfg
    return True


def cache_root() -> Path:
    return _CACHE_DIR


def paddlex_dir() -> Path:
    return _CACHE_DIR / "paddlex"


def apply_models_cache(*, force: bool = False) -> Path:
    """把 Paddle 官方模型目录指到 models_cache/paddlex，并关闭源站探活。

    Returns:
        paddlex 目录绝对路径
    """
    global _APPLIED
    if _APPLIED and not force:
        return paddlex_dir()

    try:
        from pipeline_shared.runtime_env import apply_runtime_env

        apply_runtime_env()
    except Exception as exc:
        logger.debug("runtime_env 跳过: %s", exc)

    os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")

    if not models_cache_enabled():
        logger.info("models_cache 已禁用（MODELS_CACHE_ENABLED / shared.yaml）")
        _APPLIED = True
        return Path.home() / ".paddlex"

    px = paddlex_dir()
    px.mkdir(parents=True, exist_ok=True)
    fake_home = _CACHE_DIR / "home"
    fake_home.mkdir(parents=True, exist_ok=True)
    link = fake_home / ".paddlex"
    try:
        if link.is_symlink() or link.exists():
            if link.resolve() != px.resolve():
                if link.is_symlink() or link.is_file():
                    link.unlink()
                elif link.is_dir() and not any(link.iterdir()):
                    link.rmdir()
                else:
                    # 勿强删已有目录内容；仅在可替换 symlink 时处理
                    pass
        if not link.exists():
            link.symlink_to(px, target_is_directory=True)
    except OSError as e:
        logger.warning("无法创建 .paddlex 软链接: %s；将直接 export 路径提示", e)

    # 本机与容器统一：HOME 指向 models_cache/home，权重落在 models_cache/paddlex
    # Compose 另将宿主机 paddlex 挂到 /app/pipeline_all/models_cache/paddlex，保证容器内也有实体文件
    os.environ["HOME"] = str(fake_home)
    os.environ["MODELS_CACHE_ROOT"] = str(_CACHE_DIR)
    logger.info(
        "models_cache 已启用 home=%s paddlex=%s",
        fake_home,
        px,
    )
    _APPLIED = True
    return px


def status() -> dict[str, Any]:
    return {
        "enabled": models_cache_enabled(),
        "applied": _APPLIED,
        "cache_root": str(cache_root()),
        "paddlex": str(paddlex_dir()),
        "HOME": os.environ.get("HOME", ""),
        "PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK": os.environ.get(
            "PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", ""
        ),
    }
