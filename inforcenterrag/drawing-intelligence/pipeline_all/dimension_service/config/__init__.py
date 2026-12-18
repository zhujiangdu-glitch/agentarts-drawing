"""配置加载子包。

提供 YAML 配置解析、``PipelineConfig`` 不可变视图，以及各能力模块的配置构建函数。
"""

from .loader import (
    PipelineConfig,
    build_layout_detection_config,
    build_ocr_postprocess_config,
    build_symbol_detection_config,
    load_config,
)

__all__ = [
    "PipelineConfig",
    "build_layout_detection_config",
    "build_ocr_postprocess_config",
    "build_symbol_detection_config",
    "load_config",
]
