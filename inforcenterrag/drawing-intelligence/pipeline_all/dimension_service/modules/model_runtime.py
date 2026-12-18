"""GPU 池已迁到 AI 模型服务；本模块保留空操作以兼容启动钩子。"""

from __future__ import annotations

import logging
from typing import Optional

from dimension_service.config import PipelineConfig, load_config

logger = logging.getLogger(__name__)


def warmup_layout_pool(cfg: Optional[PipelineConfig] = None) -> None:
    del cfg
    logger.info("跳过 layout GPU 预热：推理已迁到 AI 模型服务")


def warmup_symbol(cfg: Optional[PipelineConfig] = None) -> None:
    del cfg
    logger.info("跳过 symbol GPU 预热：推理已迁到 AI 模型服务")


def warmup_runtime(cfg: Optional[PipelineConfig] = None) -> None:
    warmup_layout_pool(cfg or load_config())
    warmup_symbol(cfg)


def symbol_resident_enabled(cfg: PipelineConfig) -> bool:
    del cfg
    return False


def get_layout_pool():
    raise RuntimeError("layout 池已迁到 AI 模型服务")


def get_symbol_detector(*_args, **_kwargs):
    raise RuntimeError("symbol 常驻实例已迁到 AI 模型服务")
