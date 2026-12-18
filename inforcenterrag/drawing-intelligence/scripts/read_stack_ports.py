#!/usr/bin/env python3
"""从 pipeline_all/config/*.yaml 读取本机全栈 HTTP 端口与 Redis（供 run/stop_local_stack.sh）。"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


def _pipeline_all() -> Path:
    env = os.environ.get("PIPELINE_ALL")
    if env:
        return Path(env).expanduser().resolve()
    root = Path(__file__).resolve().parents[1]
    return (root / "pipeline_all").resolve()


def main() -> int:
    parser = argparse.ArgumentParser(description="读取本机全栈端口与 Redis")
    parser.add_argument(
        "--format",
        choices=("shell", "json"),
        default="shell",
        help="shell：供 bash eval；json：机器可读",
    )
    args = parser.parse_args()

    pa = _pipeline_all()
    sys.path.insert(0, str(pa))
    os.chdir(pa)

    from pipeline_shared.redis_config import parse_redis_probe_target, redis_endpoint, resolve_queue_redis_url
    from pipeline_shared.service_registry import load_stack_http_ports

    ports = load_stack_http_ports()
    redis_host, redis_port = redis_endpoint()
    gateway_redis = resolve_queue_redis_url({}, env_keys=("REDIS_URL",), default_db=1)
    probe_host, probe_port = parse_redis_probe_target(gateway_redis)

    if args.format == "json":
        print(
            json.dumps(
                {
                    "http_ports": ports,
                    "redis": {"host": redis_host, "port": redis_port, "probe_host": probe_host, "probe_port": probe_port},
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    for key, value in ports.items():
        print(f"PORT_{key.upper()}={value}")
    ordered = (
        ports["text_extract"],
        ports["dimension"],
        ports["orientation"],
        ports["audit_model"],
        ports["audit_engine"],
        ports["config_schema"],
        ports["standard"],
        ports["gateway"],
        ports["eval_console"],
        ports["cell_viz"],
        ports["prt_cell_viz"],
    )
    print(f'ALL_PORTS="{" ".join(str(p) for p in ordered)}"')
    print(f"REDIS_HOST={probe_host}")
    print(f"REDIS_PORT={probe_port}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
