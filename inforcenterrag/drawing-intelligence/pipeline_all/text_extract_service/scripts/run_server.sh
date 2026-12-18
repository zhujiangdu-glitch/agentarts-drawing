#!/usr/bin/env bash
# 仅启动 API；本地开发推荐 ./scripts/run_all.sh（API + Worker 合一）
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH="$(dirname "$PWD"):${PYTHONPATH:-}"
echo "[api] 提示：queue.enabled=true 时请使用 ./scripts/run_all.sh 或另开终端运行 run_workers.sh"
exec python -m text_extract_service 2>&1 | while IFS= read -r line; do printf '[api] %s\n' "$line"; done
