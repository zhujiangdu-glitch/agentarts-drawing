#!/usr/bin/env bash
# [SERVICE-SHELL] 启动图纸方向校正 HTTP 服务（默认 0.0.0.0:8069）
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH="$(dirname "$PWD"):${PYTHONPATH:-}"
export PIPELINE_CONFIG="${PIPELINE_CONFIG:-$(dirname "$PWD")/config/orientation-service.yaml}"
exec python -m orientation_service.serve 2>&1 | while IFS= read -r line; do printf '[orientation] %s\n' "$line"; done
