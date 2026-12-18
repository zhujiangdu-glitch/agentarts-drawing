"""启动 orientation-service HTTP（默认 :8069）。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_PKG_ROOT = Path(__file__).resolve().parent.parent
if str(_PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(_PKG_ROOT))

try:
    if str(_PKG_ROOT.parent) not in sys.path:
        sys.path.insert(0, str(_PKG_ROOT.parent))
    from models_cache.bootstrap import apply_models_cache

    apply_models_cache()
except Exception:
    pass

import uvicorn

from orientation_service.config.loader import load_config


def main() -> None:
    if not os.environ.get("PIPELINE_CONFIG") and not os.environ.get("ORIENTATION_CONFIG"):
        central = Path(__file__).resolve().parents[1] / "config" / "orientation-service.yaml"
        if central.is_file():
            os.environ["PIPELINE_CONFIG"] = str(central)
    cfg = load_config()
    uvicorn.run(
        "orientation_service.api.app:app",
        host=cfg.host,
        port=cfg.port,
        reload=False,
        log_level="info",
    )


if __name__ == "__main__":
    main()
