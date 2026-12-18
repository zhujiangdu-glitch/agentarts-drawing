#!/usr/bin/env bash
# 校验 models_cache（开源 Paddle 缓存）是否可被 Compose 使用
# 自研检测权重请用：bash deploy/scripts/verify_model_weights.sh
set -euo pipefail

DEPLOY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# 产品根 = deploy 上一级（drawing-intelligence/），内含 pipeline_all/
PRODUCT_ROOT="$(cd "${DEPLOY_DIR}/.." && pwd)"
CACHE="${PRODUCT_ROOT}/pipeline_all/models_cache"

RED='\033[0;31m'
GREEN='\033[0;32m'
NC='\033[0m'
ok() { echo -e "${GREEN}[OK]${NC} $*"; }
fail() { echo -e "${RED}[FAIL]${NC} $*"; exit 1; }

echo "=== models_cache 校验（开源 / Paddle）==="
echo "路径: ${CACHE}"

[[ -d "${CACHE}/paddlex" ]] || fail "缺少 paddlex/"
ok "paddlex/ 存在"

file_count="$(find "${CACHE}/paddlex" -type f ! -name '.gitkeep' 2>/dev/null | wc -l | tr -d ' ')"
[[ "${file_count}" -gt 0 ]] || fail "paddlex 无模型文件（请 prefetch 或解压离线包）"
ok "paddlex 文件数: ${file_count}"

if [[ -d "${CACHE}/paddlex/official_models/PP-DocLayout-L" ]]; then
  ok "发现 PP-DocLayout-L"
else
  echo "警告: 未找到 official_models/PP-DocLayout-L（标准切图首次仍可能下载）"
fi

if [[ -d "${CACHE}/weights" ]] && compgen -G "${CACHE}/weights/*.pt" > /dev/null; then
  echo "警告: models_cache/weights/ 仍有 .pt（自研权重应迁至 pipeline_all/model_weights/）"
fi

ok "校验通过（可启动 compose；推理服务须挂载 /root/.paddlex）"
echo "提示: 自研权重请另跑 bash ${DEPLOY_DIR}/scripts/verify_model_weights.sh"
