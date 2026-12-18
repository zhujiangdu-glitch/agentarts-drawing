#!/usr/bin/env bash
# 一键启动 text-extract-service：API + Worker（单终端，日志带 [api]/[worker] 前缀）
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH="$(dirname "$PWD"):${PYTHONPATH:-}"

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

echo "[launcher] 启动 text-extract Worker（Redis 队列）…"
python -m text_extract_service.workers 2>&1 | prefix "worker" &
WORKER_PID=$!

sleep 1
if ! kill -0 "$WORKER_PID" 2>/dev/null; then
  echo "[launcher] Worker 启动失败，请检查 Redis 与 queue.enabled" >&2
  exit 1
fi

echo "[launcher] 启动 text-extract API（http://0.0.0.0:8070）…"
echo "[launcher] Ctrl+C 将同时停止 API 与 Worker"
python -m text_extract_service 2>&1 | prefix "api"
