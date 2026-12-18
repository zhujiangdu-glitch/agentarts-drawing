#!/usr/bin/env bash
# 按 config/default.yaml → queue.worker_processes 启动 ARQ Worker
set -euo pipefail
cd "$(dirname "$0")/.."
exec python -m drawing_review_service.workers
