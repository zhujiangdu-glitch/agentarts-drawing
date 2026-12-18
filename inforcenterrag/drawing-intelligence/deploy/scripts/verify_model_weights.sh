#!/usr/bin/env bash
# 自研权重已迁至同级 ai-model-service；本仓不再持有 registry。
set -euo pipefail

DEPLOY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PRODUCT_ROOT="$(cd "${DEPLOY_DIR}/.." && pwd)"
AMS="$(cd "${PRODUCT_ROOT}/../ai-model-service" && pwd)"

echo "=== model_weights 校验 ==="
echo "应用仓 drawing-intelligence 已瘦身，权重不在 pipeline_all/model_weights"

if [[ -L "${PRODUCT_ROOT}/pipeline_all/model_weights" ]]; then
  echo "[FAIL] 应用仓 model_weights 仍是软链，请删除" >&2
  exit 1
fi

if [[ -x "${AMS}/scripts/verify_model_weights.sh" || -f "${AMS}/scripts/verify_model_weights.sh" ]]; then
  echo "转发到 ${AMS}/scripts/verify_model_weights.sh"
  bash "${AMS}/scripts/verify_model_weights.sh"
  exit $?
fi

if [[ -f "${AMS}/model_weights/registry.yaml" ]]; then
  echo "[FAIL] 找到 ${AMS}/model_weights 但缺少 scripts/verify_model_weights.sh" >&2
  exit 1
fi

echo "[OK] 未找到同级 ai-model-service，跳过权重校验"
