"""本栈 HTTP 服务地址：从各服务 config/*.yaml 的 server 段推导（单一事实来源）。"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping

# service 键 → pipeline_all/config 下入口 yaml
SERVICE_CONFIG_FILES: dict[str, str] = {
    "text_extract": "text-extract.yaml",
    "dimension": "dimension-service.yaml",
    "orientation": "orientation-service.yaml",
    "audit_model": "audit-model.yaml",
    "audit_engine": "audit-engine.yaml",
    "config_schema": "config-schema.yaml",
    "standard": "standard-service.yaml",
    "gateway": "review-gateway.yaml",
    "eval_console": "eval-console.yaml",
}

_LOCAL_CLIENT_HOST = "127.0.0.1"


def pipeline_all_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _bind_host_for_client(bind_host: str, *, client_host: str = _LOCAL_CLIENT_HOST) -> str:
    host = str(bind_host or "0.0.0.0").strip()
    if host in ("0.0.0.0", "::", "", "*"):
        return client_host
    return host


@lru_cache(maxsize=32)
def _load_service_yaml(config_file: str) -> dict[str, Any]:
    from drawing_review_service.config.yaml_loader import load_yaml_with_includes

    path = pipeline_all_root() / "config" / config_file
    data = load_yaml_with_includes(path)
    return data if isinstance(data, dict) else {}


def server_endpoint(service: str, *, client_host: str = _LOCAL_CLIENT_HOST) -> tuple[str, int]:
    """返回 (client_host, port)。"""
    config_file = SERVICE_CONFIG_FILES.get(service)
    if not config_file:
        raise KeyError(f"未知服务: {service}")
    data = _load_service_yaml(config_file)
    srv = data.get("server") or {}
    host = _bind_host_for_client(str(srv.get("host") or "0.0.0.0"), client_host=client_host)
    port = int(srv.get("port") or 0)
    if port <= 0:
        raise ValueError(f"{config_file} 缺少 server.port")
    return host, port


def local_http_url(service: str, *, client_host: str = _LOCAL_CLIENT_HOST) -> str:
    host, port = server_endpoint(service, client_host=client_host)
    return f"http://{host}:{port}"


def resolve_http_base_url(
    *,
    service: str,
    explicit: str | None = None,
    env_key: str | None = None,
    client_host: str = _LOCAL_CLIENT_HOST,
) -> str:
    """显式 base_url / 环境变量优先；否则从目标服务 config 推导。"""
    if explicit and str(explicit).strip():
        return str(explicit).strip().rstrip("/")
    if env_key:
        env_val = os.environ.get(env_key, "").strip()
        if env_val:
            return env_val.rstrip("/")
    return local_http_url(service, client_host=client_host)


def load_stack_http_ports() -> dict[str, int]:
    """供 run_local_stack / stop_local_stack 使用。"""
    out: dict[str, int] = {}
    for key, config_file in SERVICE_CONFIG_FILES.items():
        _, port = server_endpoint(key)
        out[key] = port
    te = _load_service_yaml("text-extract.yaml")
    dwg_dbg = (te.get("dwg_text") or {}).get("debug") or {}
    prt_dbg = (te.get("prt_text") or {}).get("debug") or {}
    out["cell_viz"] = int(dwg_dbg.get("cell_viz_port") or 8092)
    out["prt_cell_viz"] = int(prt_dbg.get("cell_viz_port") or 8093)
    return out


def clear_cache() -> None:
    _load_service_yaml.cache_clear()
