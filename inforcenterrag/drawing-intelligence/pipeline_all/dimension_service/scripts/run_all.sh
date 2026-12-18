#!/usr/bin/env bash
# [SERVICE-SHELL] 一键：dimension API + Worker（单终端）
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH="$(dirname "$PWD"):${PYTHONPATH:-}"
export PIPELINE_CONFIG="${PIPELINE_CONFIG:-$(dirname "$PWD")/config/dimension-service.yaml}"

prefix() {
  local tag="$1"
  while IFS= read -r line || [[ -n "$line" ]]; do
    printf '[%s] %s\n' "$tag" "$line"
  done
}

cleanup() {
  if [[ -n "${WORKER_PID:-}" ]] && kill -0 "$WORKER_PID" 2>/dev/null; then
    kill "$WORKER_PID" 2>/dev/null || true
    wait "$WORKER_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

echo "[launcher] 启动 dimension Worker（Redis 队列）…"
python -m dimension_service.workers 2>&1 | prefix "worker" &
WORKER_PID=$!
sleep 1
if ! kill -0 "$WORKER_PID" 2>/dev/null; then
  echo "[launcher] Worker 启动失败，请检查 Redis 与 queue.enabled" >&2
  exit 1
fi

echo "[launcher] 启动 dimension API（http://0.0.0.0:8068）…"
echo "[launcher] Ctrl+C 将同时停止 API 与 Worker"
python -m dimension_service.serve 2>&1 | prefix "api"
