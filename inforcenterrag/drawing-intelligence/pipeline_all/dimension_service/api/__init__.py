"""HTTP API 子包。

基于 FastAPI 暴露尺寸识别 REST 接口，供外部系统通过 HTTP 调用 Pipeline。
"""

from .app import app

__all__ = ["app"]
