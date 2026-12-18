#!/usr/bin/env bash
# =============================================================================
# pack_release.sh —— 打「离线交付包」（给模拟机 / 客户机 docker load 用）
#
# 【前置】本机已有三套镜像（没有就先分别 build）：
#   1) drawing-intelligence/license-server:latest
#   2) ai-model-service:gpu
#   3) drawing-intelligence/app:latest
#   改过 ai-model requirements 时：cd ai-model-service/deploy && NO_CACHE=1 bash scripts/build_image.sh
#
# 【默认产出】OUT_DIR（默认 /tmp/drawing-release）：
#   drawing-migrate-app.tar.gz
#   drawing-migrate-license-server.tar.gz / drawing-migrate-ai-model-service.tar.gz
#   drawing-migrate-redis.tar.gz
#   drawing-migrate-license-runtime.tar.gz / drawing-migrate-ai-model-runtime.tar.gz
#   drawing-migrate-product-config.tar.gz
#   drawing-migrate-models.tar.gz          # 开源 models_cache（默认开）
#   drawing-intelligence-deploy.tar.gz
#   drawing-migrate-data-<profile>.tar.gz
#   drawing-migrate-file-crypto-runtime.tar.gz  # 旁路解密 jar（默认开；不含 SO/lic）
#   MANIFEST.txt
#
# 【常用】
#   cd drawing-intelligence/deploy
#   DATA_PROFILE=factory bash scripts/pack_release.sh
#   INCLUDE_AI_MODEL=0 INCLUDE_LICENSE_SERVER=0 …   # 只重打部分
#   # 仅重打业务镜像（网关解密逻辑等）：
#   INCLUDE_LICENSE_SERVER=0 INCLUDE_AI_MODEL=0 INCLUDE_REDIS=0 \
#     INCLUDE_RUNTIME=0 INCLUDE_MODELS=0 INCLUDE_DATA_SEED=0 INCLUDE_FILE_CRYPTO=0 \
#     bash scripts/pack_release.sh
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=_paths.sh
source "${SCRIPT_DIR}/_paths.sh"
cd "${DEPLOY_DIR}"

OUT_DIR="${OUT_DIR:-/tmp/drawing-release}"
INCLUDE_REDIS="${INCLUDE_REDIS:-1}"
INCLUDE_MODELS="${INCLUDE_MODELS:-1}"
INCLUDE_RUNTIME="${INCLUDE_RUNTIME:-1}"
INCLUDE_DATA_SEED="${INCLUDE_DATA_SEED:-1}"
INCLUDE_FILE_CRYPTO="${INCLUDE_FILE_CRYPTO:-1}"
DATA_PROFILE="${DATA_PROFILE:-factory}"
APP_IMAGE="${APP_IMAGE:-drawing-intelligence/app:latest}"
LICENSE_IMAGE="${LICENSE_IMAGE:-drawing-intelligence/license-server:latest}"
AI_MODEL_IMAGE="${AI_MODEL_IMAGE:-ai-model-service:gpu}"
INCLUDE_LICENSE_SERVER="${INCLUDE_LICENSE_SERVER:-1}"
INCLUDE_AI_MODEL="${INCLUDE_AI_MODEL:-1}"

GIT_SHA="$(git -C "${PRODUCT_ROOT}" rev-parse --short HEAD 2>/dev/null || echo unknown)"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"

mkdir -p "${OUT_DIR}"
MANIFEST="${OUT_DIR}/MANIFEST.txt"

echo "==> pack_release → ${OUT_DIR}"
{
  echo "stamp=${STAMP}"
  echo "git_sha=${GIT_SHA}"
  echo "product_root=${PRODUCT_ROOT}"
  echo "app_image=${APP_IMAGE}"
  echo "license_image=${LICENSE_IMAGE}"
  echo "ai_model_image=${AI_MODEL_IMAGE}"
  echo "data_profile=${DATA_PROFILE}"
  echo "include_models=${INCLUDE_MODELS}"
  echo "include_runtime=${INCLUDE_RUNTIME}"
  echo "include_file_crypto=${INCLUDE_FILE_CRYPTO}"
} > "${MANIFEST}"

# ---------- 1) 业务 app ----------
if ! docker image inspect "${APP_IMAGE}" >/dev/null 2>&1; then
  echo "缺少镜像 ${APP_IMAGE}，请先：cd ${DEPLOY_DIR} && bash scripts/build_image.sh" >&2
  exit 1
fi
echo "==> docker save ${APP_IMAGE}"
docker save "${APP_IMAGE}" | gzip > "${OUT_DIR}/drawing-migrate-app.tar.gz"
echo "app_tar=drawing-migrate-app.tar.gz" >> "${MANIFEST}"

# ---------- 2) DEK 镜像 ----------
if [[ "${INCLUDE_LICENSE_SERVER}" == "1" ]]; then
  if docker image inspect "${LICENSE_IMAGE}" >/dev/null 2>&1; then
    echo "==> docker save ${LICENSE_IMAGE}"
    docker save "${LICENSE_IMAGE}" | gzip > "${OUT_DIR}/drawing-migrate-license-server.tar.gz"
    echo "license_tar=drawing-migrate-license-server.tar.gz" >> "${MANIFEST}"
  else
    echo "警告: 无 ${LICENSE_IMAGE}，跳过" >&2
  fi
fi

# ---------- 3) GPU 算力镜像 ----------
if [[ "${INCLUDE_AI_MODEL}" == "1" ]]; then
  if docker image inspect "${AI_MODEL_IMAGE}" >/dev/null 2>&1; then
    echo "==> docker save ${AI_MODEL_IMAGE}"
    docker save "${AI_MODEL_IMAGE}" | gzip > "${OUT_DIR}/drawing-migrate-ai-model-service.tar.gz"
    echo "ai_model_tar=drawing-migrate-ai-model-service.tar.gz" >> "${MANIFEST}"
  else
    echo "警告: 无 ${AI_MODEL_IMAGE}，跳过" >&2
  fi
fi

# ---------- 4) Redis ----------
if [[ "${INCLUDE_REDIS}" == "1" ]]; then
  echo "==> docker save redis:7-alpine"
  docker pull redis:7-alpine >/dev/null 2>&1 || true
  docker save redis:7-alpine | gzip > "${OUT_DIR}/drawing-migrate-redis.tar.gz"
  echo "redis_tar=drawing-migrate-redis.tar.gz" >> "${MANIFEST}"
fi

# ---------- 5) 运行骨架（license / ai-model / product config）----------
if [[ "${INCLUDE_RUNTIME}" == "1" ]]; then
  echo "==> pack_runtime_skeletons"
  OUT_DIR="${OUT_DIR}" bash "${SCRIPT_DIR}/pack_runtime_skeletons.sh"
  echo "license_runtime_tar=drawing-migrate-license-runtime.tar.gz" >> "${MANIFEST}"
  echo "ai_model_runtime_tar=drawing-migrate-ai-model-runtime.tar.gz" >> "${MANIFEST}"
  echo "product_config_tar=drawing-migrate-product-config.tar.gz" >> "${MANIFEST}"
fi

# ---------- 6) 开源 models_cache（默认开）----------
if [[ "${INCLUDE_MODELS}" == "1" ]]; then
  echo "==> pack_models_cache"
  bash "${SCRIPT_DIR}/pack_models_cache.sh" "${OUT_DIR}/drawing-migrate-models.tar.gz"
  echo "models_tar=drawing-migrate-models.tar.gz" >> "${MANIFEST}"
fi

# ---------- 6b) 旁路解密运行时（jar；推荐宿主机跑，不进业务镜像）----------
if [[ "${INCLUDE_FILE_CRYPTO}" == "1" ]]; then
  echo "==> pack_file_crypto_runtime"
  OUT_DIR="${OUT_DIR}" bash "${SCRIPT_DIR}/pack_file_crypto_runtime.sh"
  echo "file_crypto_runtime_tar=drawing-migrate-file-crypto-runtime.tar.gz" >> "${MANIFEST}"
fi

# ---------- 7) deploy 目录 ----------
echo "==> pack deploy/（排除 .env、wheels；保留 .env.example）"
tar -czf "${OUT_DIR}/drawing-intelligence-deploy.tar.gz" \
  --exclude='.env' --exclude='*/.env' \
  --exclude='wheels' --exclude='wheels/*' \
  -C "${PRODUCT_ROOT}" deploy
# 注意：pipefail + grep -q 会因 tar SIGPIPE 误判失败，用计数
if [[ "$(tar -tzf "${OUT_DIR}/drawing-intelligence-deploy.tar.gz" | grep -cx 'deploy/\.env\.example' || true)" -lt 1 ]]; then
  echo "错误: 交付包缺少 deploy/.env.example" >&2
  exit 1
fi
echo "deploy_tar=drawing-intelligence-deploy.tar.gz" >> "${MANIFEST}"

# ---------- 8) data 出厂种子 ----------
if [[ "${INCLUDE_DATA_SEED}" == "1" ]]; then
  echo "==> pack_data_seed PROFILE=${DATA_PROFILE}"
  OUT="${OUT_DIR}/drawing-migrate-data-${DATA_PROFILE}.tar.gz" \
    DATA_PROFILE="${DATA_PROFILE}" \
    bash "${SCRIPT_DIR}/pack_data_seed.sh"
  echo "data_seed_tar=drawing-migrate-data-${DATA_PROFILE}.tar.gz" >> "${MANIFEST}"
fi

echo "==> 完成"
ls -lh "${OUT_DIR}"
cat "${MANIFEST}"
