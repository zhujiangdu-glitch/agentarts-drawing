#!/usr/bin/env bash
# [SERVICE-SHELL] 启动标注/尺寸识别 HTTP 服务（默认 0.0.0.0:8068）
# 推荐本机全栈：./scripts/run_all.sh（API + Worker）
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH="$(dirname "$PWD"):${PYTHONPATH:-}"
export PIPELINE_CONFIG="${PIPELINE_CONFIG:-$(dirname "$PWD")/config/dimension-service.yaml}"
exec python -m dimension_service.serve 2>&1 | while IFS= read -r line; do printf '[dimension] %s\n' "$line"; done
