"""启动 text-extract-service。"""

from __future__ import annotations

import sys
from pathlib import Path

import uvicorn

_PA = Path(__file__).resolve().parents[1]
if str(_PA) not in sys.path:
    sys.path.insert(0, str(_PA))
try:
    from models_cache.bootstrap import apply_models_cache

    apply_models_cache()
except Exception:
    pass

from text_extract_service.config import load_config


def main() -> None:
    cfg = load_config()
    uvicorn.run(
        "text_extract_service.api.app:app",
        host=cfg.host,
        port=cfg.port,
        reload=False,
        log_level="info",
    )


if __name__ == "__main__":
    main()
