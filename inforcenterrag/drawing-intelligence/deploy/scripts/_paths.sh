# 供其它 deploy/scripts 共用：产品根与 pipeline_all 路径（勿用 ../../pipeline_all）
# shellcheck shell=bash
DEPLOY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PRODUCT_ROOT="$(cd "${DEPLOY_DIR}/.." && pwd)"
PIPELINE_ALL="${PRODUCT_ROOT}/pipeline_all"
