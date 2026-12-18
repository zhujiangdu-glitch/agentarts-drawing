#!/usr/bin/env bash
# 本机每日 CI：git pull → 变更则 rebuild → compose smoke
# 建议 crontab: 0 2 * * * cd /path/to/drawing-intelligence/deploy && bash scripts/ci_daily.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=_paths.sh
source "${SCRIPT_DIR}/_paths.sh"

LOG_DIR="${PRODUCT_ROOT}/logs/deploy-ci"
mkdir -p "${LOG_DIR}"
STATE="${LOG_DIR}/last_ok.sha"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
RUN_LOG="${LOG_DIR}/daily_${STAMP}.log"

REPO_ROOT="$(git -C "${PRODUCT_ROOT}" rev-parse --show-toplevel 2>/dev/null || echo "${PRODUCT_ROOT}")"
FORCE_BUILD="${FORCE_BUILD:-0}"
SKIP_PULL="${SKIP_PULL:-0}"

exec > >(tee -a "${RUN_LOG}") 2>&1
echo "==> ci_daily ${STAMP} repo=${REPO_ROOT}"

cd "${REPO_ROOT}"
if [[ "${SKIP_PULL}" != "1" ]]; then
  echo "==> git pull"
  git pull --ff-only
fi

HEAD="$(git rev-parse HEAD)"
PREV="$(cat "${STATE}" 2>/dev/null || true)"

need_build=0
if [[ "${FORCE_BUILD}" == "1" ]]; then
  need_build=1
  echo "==> FORCE_BUILD=1"
elif [[ -z "${PREV}" ]]; then
  need_build=1
  echo "==> 无上次成功记录，将 build"
elif [[ "${HEAD}" != "${PREV}" ]]; then
  # 仅当 deploy / pipeline_all / Dockerfile 相关路径有变更才 rebuild
  if git diff --name-only "${PREV}" "${HEAD}" | grep -E \
    '^(drawing-intelligence/)?(deploy/|pipeline_all/)' >/dev/null; then
    need_build=1
    echo "==> 检测到 deploy/pipeline_all 变更，将 build"
  else
    echo "==> 代码有更新但与部署无关，跳过 build"
  fi
else
  echo "==> HEAD 未变，跳过 build"
fi

export SKIP_BUILD=1
if [[ "${need_build}" == "1" ]]; then
  export SKIP_BUILD=0
fi

bash "${SCRIPT_DIR}/ci_package_smoke.sh"
echo "${HEAD}" > "${STATE}"
echo "==> daily OK  wrote ${STATE}"
