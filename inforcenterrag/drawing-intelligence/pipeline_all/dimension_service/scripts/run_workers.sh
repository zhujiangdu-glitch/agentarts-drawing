#!/usr/bin/env bash
# [SERVICE-SHELL] 仅启动 dimension ARQ Worker
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH="$(dirname "$PWD"):${PYTHONPATH:-}"
export PIPELINE_CONFIG="${PIPELINE_CONFIG:-$(dirname "$PWD")/config/dimension-service.yaml}"
exec python -m dimension_service.workers 2>&1 | while IFS= read -r line; do printf '[dimension-worker] %s\n' "$line"; done
