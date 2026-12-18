#!/usr/bin/env bash
# 一条龙：构建（可选）→ compose up → 权重/缓存校验 → verify_stack
# 用法：
#   cd deploy && bash scripts/ci_package_smoke.sh
#   SKIP_BUILD=1 bash scripts/ci_package_smoke.sh          # 复用已有镜像
#   REQUIRE_MODELS_CACHE=1 bash scripts/ci_package_smoke.sh
#   COMPOSE_GPU=1 PADDLE_DEVICE=gpu TORCH_DEVICE=gpu bash scripts/ci_package_smoke.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=_paths.sh
source "${SCRIPT_DIR}/_paths.sh"
cd "${DEPLOY_DIR}"

SKIP_BUILD="${SKIP_BUILD:-0}"
REQUIRE_MODELS_CACHE="${REQUIRE_MODELS_CACHE:-0}"
COMPOSE_GPU="${COMPOSE_GPU:-0}"
LOG_DIR="${PRODUCT_ROOT}/logs/deploy-ci"
mkdir -p "${LOG_DIR}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
RUN_LOG="${LOG_DIR}/smoke_${STAMP}.log"

COMPOSE=(docker compose -f compose.yml)
if [[ "${COMPOSE_GPU}" == "1" ]]; then
  COMPOSE=(docker compose -f compose.yml -f compose.gpu.yml)
fi

exec > >(tee -a "${RUN_LOG}") 2>&1

echo "==> ci_package_smoke ${STAMP}"
echo "    PRODUCT_ROOT=${PRODUCT_ROOT}"
echo "    SKIP_BUILD=${SKIP_BUILD} COMPOSE_GPU=${COMPOSE_GPU}"

if [[ "${SKIP_PREFLIGHT:-0}" != "1" ]]; then
  echo "==> preflight（端口/Docker）"
  bash "${SCRIPT_DIR}/preflight.sh" || {
    echo "前置检查未通过。本机已有栈在跑时可 SKIP_PREFLIGHT=1；否则改 .env 端口或停占用进程。"
    exit 1
  }
fi

if [[ ! -f "${DEPLOY_DIR}/.env" ]]; then
  echo "警告: 无 ${DEPLOY_DIR}/.env ，请从 .env.example 复制并填写 Token" >&2
fi

if [[ "${SKIP_BUILD}" != "1" ]]; then
  echo "==> build_image.sh"
  bash "${SCRIPT_DIR}/build_image.sh"
else
  echo "==> 跳过 build（SKIP_BUILD=1）"
fi

echo "==> verify_model_weights"
bash "${SCRIPT_DIR}/verify_model_weights.sh"

if [[ "${REQUIRE_MODELS_CACHE}" == "1" ]]; then
  echo "==> verify_models_cache（必过）"
  bash "${SCRIPT_DIR}/verify_models_cache.sh"
else
  echo "==> verify_models_cache（可选）"
  bash "${SCRIPT_DIR}/verify_models_cache.sh" || echo "警告: models_cache 未就绪（离线首次推理可能下载）"
fi

echo "==> compose up -d"
"${COMPOSE[@]}" up -d --pull never

echo "==> 等待健康…"
sleep 8
bash "${SCRIPT_DIR}/verify_stack.sh"

echo "==> smoke OK  log=${RUN_LOG}"
