#!/usr/bin/env bash
# 同机模拟路径 A：对已有 app 镜像做 save→load 校验 +（可选）独立 project 起栈冒烟。
# 默认只验证 load 可用，避免与本机 8080 端口冲突；完整起栈需：
#   FULL_UP=1 COMPOSE_PROJECT_NAME=di-migrate-smoke bash scripts/ci_migrate_smoke.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=_paths.sh
source "${SCRIPT_DIR}/_paths.sh"
cd "${DEPLOY_DIR}"

APP_IMAGE="${APP_IMAGE:-drawing-intelligence/app:latest}"
FULL_UP="${FULL_UP:-0}"
TMP="${TMPDIR:-/tmp}/di-migrate-smoke-$$"
mkdir -p "${TMP}"
cleanup() { rm -rf "${TMP}"; }
trap cleanup EXIT

echo "==> ci_migrate_smoke image=${APP_IMAGE}"

if ! docker image inspect "${APP_IMAGE}" >/dev/null 2>&1; then
  echo "缺少 ${APP_IMAGE}，请先 build_image.sh" >&2
  exit 1
fi

echo "==> save → ${TMP}/app.tar"
docker save "${APP_IMAGE}" -o "${TMP}/app.tar"
echo "==> 校验 tar 可读"
docker load -i "${TMP}/app.tar" >/dev/null
echo "==> load OK"

if [[ "${FULL_UP}" != "1" ]]; then
  echo "==> 跳过独立 compose up（设 FULL_UP=1 且改端口后可做完整冒烟）"
  echo "==> migrate-smoke（save/load）OK"
  exit 0
fi

# 完整起栈：使用独立 project，并要求 .env 里宿主机端口不与本机冲突
export COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-di-migrate-smoke}"
echo "==> compose project=${COMPOSE_PROJECT_NAME} up --no-build"
docker compose up -d --no-build --pull never
bash "${SCRIPT_DIR}/verify_stack.sh"
echo "==> migrate-smoke FULL_UP OK"
