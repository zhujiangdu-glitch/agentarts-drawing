"""[SERVICE-SHELL] 工程图纸尺寸/标注信息提取（dimension-service）。

对外暴露 Pipeline 编排入口、配置加载与结果类型。采用惰性导入（``__getattr__``）
避免在 ``import dimension_service`` 时加载全部子模块（含深度学习依赖）。

HTTP：``python -m dimension_service.serve`` 或 ``scripts/run_server.sh``（默认 :8068）。
归档目录：``dimension_service_legacy/``、``dimension_service_new/``（仅备查，勿 import）。
"""

import os

os.environ.setdefault("FLAGS_enable_pir_api", "0")

__version__ = "0.2.0"

__all__ = [
    "DimensionExtractionPipeline",
    "PipelineConfig",
    "PipelineResult",
    "load_config",
]


def __getattr__(name: str):
    """按需延迟导入公开符号，降低包级 import 的副作用与启动耗时。

    Args:
        name: 调用方请求的属性名，须为 ``__all__`` 中的符号。

    Returns:
        对应模块中的类或函数。

    Raises:
        AttributeError: 请求的名称不在公开 API 中。
    """
    if name == "load_config" or name == "PipelineConfig":
        from dimension_service.config import load_config as _lc
        from dimension_service.config import PipelineConfig as _PC

        if name == "load_config":
            return _lc
        return _PC
    if name in ("DimensionExtractionPipeline", "PipelineResult"):
        from dimension_service.pipeline import DimensionExtractionPipeline as _DEP
        from dimension_service.pipeline import PipelineResult as _PR

        if name == "DimensionExtractionPipeline":
            return _DEP
        return _PR
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
