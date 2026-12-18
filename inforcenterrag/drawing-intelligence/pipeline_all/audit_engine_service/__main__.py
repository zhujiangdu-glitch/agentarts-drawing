"""启动 audit-engine-service。"""

from __future__ import annotations

import uvicorn

from audit_engine_service.config import load_config


def main() -> None:
    cfg = load_config()
    uvicorn.run(
        "audit_engine_service.api.app:app",
        host=cfg.host,
        port=cfg.port,
        reload=False,
        log_level="info",
    )


if __name__ == "__main__":
    main()
