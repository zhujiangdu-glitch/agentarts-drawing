"""eval-console 配置加载。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict

from drawing_review_service.config.loader import ReviewServiceConfig, load_config as _load_review_config

_SERVICE_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_CONFIG = _SERVICE_ROOT / "config" / "default.yaml"


def load_config(path: str | Path | None = None) -> ReviewServiceConfig:
    cfg_path = Path(
        path or os.environ.get("EVAL_CONSOLE_CONFIG") or _DEFAULT_CONFIG
    ).expanduser().resolve()
    return _load_review_config(cfg_path)


def service_settings(cfg: ReviewServiceConfig | None = None) -> Dict[str, Any]:
    """整理控制台常用路径与 gateway 连接参数。"""
    cfg = cfg or load_config()
    raw = cfg.raw or {}
    root = _SERVICE_ROOT
    eval_root = Path(str(raw.get("eval_root") or "../drawing_review_service/eval"))
    if not eval_root.is_absolute():
        eval_root = (root / eval_root).resolve()
    rules_data = Path(str(raw.get("rules_data_dir") or "../drawing_review_service/data"))
    if not rules_data.is_absolute():
        rules_data = (root / rules_data).resolve()
    gw = raw.get("gateway") or {}
    srv = raw.get("server") or {}
    ui = raw.get("ui") or {}
    nc = raw.get("node_checks") or {}
    try:
        reason_max = int(ui.get("audit_reason_max_chars", 150))
    except (TypeError, ValueError):
        reason_max = 150
    try:
        nc_conc = int(nc.get("concurrency") or 0)
    except (TypeError, ValueError):
        nc_conc = 0
    if nc_conc <= 0:
        nc_conc = resolve_node_check_concurrency_safe()
    try:
        nc_draw_to = float(nc.get("drawing_timeout_sec") or 0)
    except (TypeError, ValueError):
        nc_draw_to = 0.0
    if nc_draw_to <= 0:
        try:
            from eval_console_service.node_checks import resolve_node_check_drawing_timeout

            nc_draw_to = resolve_node_check_drawing_timeout()
        except Exception:
            nc_draw_to = 900.0
    from pipeline_shared.service_registry import resolve_http_base_url

    return {
        "service_root": root,
        "eval_root": eval_root,
        "datasets_dir": eval_root / "datasets",
        "runs_dir": eval_root / "runs",
        "metrics_snapshots_dir": eval_root / "metrics_snapshots",
        "node_checks_dir": eval_root / "node_checks",
        "node_check_snapshots_dir": eval_root / "node_check_snapshots",
        "node_check_concurrency": max(1, nc_conc),
        "node_check_drawing_timeout_sec": float(nc_draw_to),
        "rules_data_dir": rules_data,
        "gateway_base_url": resolve_http_base_url(
            service="gateway",
            explicit=gw.get("base_url"),
            env_key="GATEWAY_BASE_URL",
        ),
        "timeout_sec": float(gw.get("timeout_sec") or 120),
        "poll_interval_sec": float(gw.get("poll_interval_sec") or 2.0),
        "poll_timeout_sec": float(gw.get("poll_timeout_sec") or 7200),
        "host": str(srv.get("host") or "0.0.0.0"),
        "port": int(srv.get("port") or 8091),
        "audit_reason_max_chars": max(0, reason_max),
    }


def resolve_node_check_concurrency_safe() -> int:
    try:
        from eval_console_service.node_checks import resolve_node_check_concurrency

        return resolve_node_check_concurrency()
    except Exception:
        return 4
