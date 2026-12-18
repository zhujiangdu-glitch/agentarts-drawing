"""[SERVICE-SHELL] 启动 dimension-service HTTP（默认 :8068）。

对外 /health、/v1/dimension/*；review-gateway 经 dimension_client 调用。
配置：config/default.yaml 的 server 段，或环境变量 DIMENSION_SERVICE_HOST/PORT。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_PKG_ROOT = Path(__file__).resolve().parent.parent
if str(_PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(_PKG_ROOT))

# 官方 Paddle 权重走 models_cache（须在首次 PaddleOCR 前）
try:
    if str(_PKG_ROOT.parent) not in sys.path:
        sys.path.insert(0, str(_PKG_ROOT.parent))
    from models_cache.bootstrap import apply_models_cache

    apply_models_cache()
except Exception:
    pass

import uvicorn

from dimension_service.config import load_config


def main() -> None:
    # 默认走中央配置；可用 DIMENSION_CONFIG / PIPELINE_CONFIG 覆盖
    if not os.environ.get("PIPELINE_CONFIG") and not os.environ.get("DIMENSION_CONFIG"):
        # serve.py → dimension_service/ → pipeline_all/config/
        central = Path(__file__).resolve().parents[1] / "config" / "dimension-service.yaml"
        if central.is_file():
            os.environ["PIPELINE_CONFIG"] = str(central)
    cfg = load_config()
    srv = (cfg.raw or {}).get("server") or {}
    host = os.environ.get("DIMENSION_SERVICE_HOST") or str(srv.get("host") or "0.0.0.0")
    port = int(os.environ.get("DIMENSION_SERVICE_PORT") or srv.get("port") or 8068)
    uvicorn.run(
        "dimension_service.api.app:app",
        host=host,
        port=port,
        reload=False,
        log_level="info",
    )


if __name__ == "__main__":
    main()
