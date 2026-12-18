"""开源模型离线缓存包。

默认启用：服务启动时调用 ``apply_models_cache()``，Paddle 官方模型写入本目录 paddlex/。
"""

from models_cache.bootstrap import apply_models_cache, models_cache_enabled, status

__all__ = ["apply_models_cache", "models_cache_enabled", "status"]
