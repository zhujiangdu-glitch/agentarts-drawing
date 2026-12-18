#!/usr/bin/env bash
# 构建 drawing-intelligence 统一镜像（gateway + 下游共用，不含 GPU 推理栈）。
#
# 用法：cd deploy && bash scripts/build_image.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${DEPLOY_DIR}"

PIP_INDEX_URL="${PIP_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}"
BASE_IMAGE="${BASE_IMAGE:-python:3.11-slim-bookworm}"
BUILD_LOG="${BUILD_LOG:-/tmp/drawing-intelligence-build.log}"

echo "==> 构建 drawing-intelligence/app:latest"
echo "    PIP_INDEX_URL=${PIP_INDEX_URL}"
echo "    BASE_IMAGE=${BASE_IMAGE}"
echo "    日志: ${BUILD_LOG}"

if [[ "${BASE_IMAGE}" == "python:3.11-slim-bookworm" ]] && ! docker image inspect "${BASE_IMAGE}" >/dev/null 2>&1; then
  echo "==> 本地无基础镜像，尝试 DaoCloud 镜像站 ..."
  if docker pull docker.m.daocloud.io/library/python:3.11-slim-bookworm; then
    docker tag docker.m.daocloud.io/library/python:3.11-slim-bookworm python:3.11-slim-bookworm
    echo "    已缓存 python:3.11-slim-bookworm"
  else
    echo "    DaoCloud 拉取失败，将直接 build（可能较慢）"
  fi
fi

echo "    提示: 仅构建 gateway 一次（各服务共用同一镜像）"

PRODUCT_ROOT="$(cd "${DEPLOY_DIR}/.." && pwd)"
if [[ -f "${DEPLOY_DIR}/.dockerignore" ]]; then
  cp -f "${DEPLOY_DIR}/.dockerignore" "${PRODUCT_ROOT}/.dockerignore"
  echo "    已同步 .dockerignore → ${PRODUCT_ROOT}/.dockerignore"
fi

export DOCKER_BUILDKIT=1
export COMPOSE_DOCKER_CLI_BUILD=1

docker compose build \
  --progress=plain \
  --build-arg "PIP_INDEX_URL=${PIP_INDEX_URL}" \
  --build-arg "BASE_IMAGE=${BASE_IMAGE}" \
  gateway \
  2>&1 | tee "${BUILD_LOG}"
build_exit=${PIPESTATUS[0]}
if [[ "${build_exit}" -ne 0 ]]; then
  echo "==> 构建失败 (exit ${build_exit})，见 ${BUILD_LOG}"
  exit "${build_exit}"
fi

echo ""
echo "==> 构建完成，验证镜像内业务依赖 ..."
docker run --rm drawing-intelligence/app:latest \
  python -c "import cv2, numpy, PIL, fastapi, yaml; print('app deps OK')"

echo ""
echo "==> 导出镜像（供离线 load）："
echo "    docker save drawing-intelligence/app:latest | gzip > /tmp/drawing-migrate-app.tar.gz"
