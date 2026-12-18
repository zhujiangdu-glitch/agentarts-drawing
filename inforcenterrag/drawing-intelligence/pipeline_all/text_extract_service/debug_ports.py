"""Debug 可视化服务端口（从 text-extract.yaml 读取）。"""

from __future__ import annotations

from typing import Any


def resolve_cell_viz_port(section: str, *, fallback: int, cli_port: int | None) -> int:
    if cli_port is not None:
        return cli_port
    from text_extract_service.config.loader import load_config

    cfg = load_config()
    debug: dict[str, Any] = ((cfg.raw or {}).get(section) or {}).get("debug") or {}
    return int(debug.get("cell_viz_port") or fallback)
