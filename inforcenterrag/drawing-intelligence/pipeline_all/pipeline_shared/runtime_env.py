"""从 shared.yaml / shared.local.yaml 读取本机运行时环境（GPU 等）。

须在首次 import paddle / torch 之前调用 ``apply_runtime_env()``。
通常由 ``models_cache.bootstrap.apply_models_cache()`` 间接调用。

优先级：已有环境变量 > shared.local.yaml > shared.yaml
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Dict

logger = logging.getLogger(__name__)

_CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"
_APPLIED = False


def _load_shared_config() -> Dict[str, Any]:
    from drawing_review_service.config.yaml_loader import deep_merge, load_yaml_with_includes

    merged: Dict[str, Any] = {}
    shared = _CONFIG_DIR / "shared.yaml"
    if shared.is_file():
        merged = load_yaml_with_includes(shared)
    local = _CONFIG_DIR / "shared.local.yaml"
    if local.is_file():
        merged = deep_merge(merged, load_yaml_with_includes(local))
    return merged


def apply_runtime_env(*, force: bool = False) -> Dict[str, str]:
    """将 ``runtime`` 段写入进程环境变量（未设置时才写入）。

    支持键：
    - ``gpu_index``：物理 GPU 序号，映射为 ``CUDA_VISIBLE_DEVICES``
    - ``cuda_visible_devices``：直接指定可见 GPU（如 ``"0"``、``"1"``、``"0,1"``）
    - ``inference_device``：``gpu`` / ``cpu``，映射为 ``INFERENCE_DEVICE``
    """
    global _APPLIED
    if _APPLIED and not force:
        return {}

    runtime = _load_shared_config().get("runtime") or {}
    if not isinstance(runtime, dict):
        _APPLIED = True
        return {}

    applied: Dict[str, str] = {}

    if not os.environ.get("CUDA_VISIBLE_DEVICES"):
        cvd = runtime.get("cuda_visible_devices")
        if cvd is None and runtime.get("gpu_index") is not None:
            cvd = str(runtime.get("gpu_index")).strip()
        if cvd is not None and str(cvd).strip():
            os.environ["CUDA_VISIBLE_DEVICES"] = str(cvd).strip()
            applied["CUDA_VISIBLE_DEVICES"] = os.environ["CUDA_VISIBLE_DEVICES"]

    if not os.environ.get("INFERENCE_DEVICE"):
        idev = runtime.get("inference_device")
        if idev is not None and str(idev).strip():
            os.environ["INFERENCE_DEVICE"] = str(idev).strip().lower()
            applied["INFERENCE_DEVICE"] = os.environ["INFERENCE_DEVICE"]

    if applied:
        logger.info("runtime 环境已从 shared 配置应用: %s", applied)

    _APPLIED = True
    return applied
