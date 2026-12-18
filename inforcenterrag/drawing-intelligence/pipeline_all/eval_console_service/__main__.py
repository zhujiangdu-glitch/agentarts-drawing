"""启动 eval-console :8091。"""

from __future__ import annotations

import uvicorn

from eval_console_service.config import load_config, service_settings


def main() -> None:
    cfg = load_config()
    s = service_settings(cfg)
    uvicorn.run(
        "eval_console_service.api.app:app",
        host=s["host"],
        port=s["port"],
        reload=False,
        log_level="info",
    )


if __name__ == "__main__":
    main()
