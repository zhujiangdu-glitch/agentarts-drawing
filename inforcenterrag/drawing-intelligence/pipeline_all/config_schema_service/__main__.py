"""启动 config-schema-service。"""

from __future__ import annotations

import uvicorn

from config_schema_service.config import load_config


def main() -> None:
    cfg = load_config()
    srv = (cfg.raw or {}).get("server") or {}
    uvicorn.run(
        "config_schema_service.api.app:app",
        host=str(srv.get("host") or "0.0.0.0"),
        port=int(srv.get("port") or 8072),
        reload=False,
        log_level="info",
    )


if __name__ == "__main__":
    main()
