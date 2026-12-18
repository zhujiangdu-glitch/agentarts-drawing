#!/usr/bin/env bash
# 同机 Compose 栈健康与 gateway 冒烟验收（迁移后于目标机执行）
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=_paths.sh
source "${SCRIPT_DIR}/_paths.sh"

if [[ -f "$DEPLOY_DIR/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$DEPLOY_DIR/.env" 2>/dev/null || true
  set +a
fi

GW_PORT="${GATEWAY_HOST_PORT:-8080}"
BASE="${1:-http://127.0.0.1:${GW_PORT}}"
BASE="${BASE%/}"
if [[ "$BASE" =~ ^https?://[^/:]+$ ]]; then
  BASE="${BASE}:${GW_PORT}"
fi

RED='\033[0;31m'
GREEN='\033[0;32m'
YEL='\033[0;33m'
NC='\033[0m'

ok() { echo -e "${GREEN}[OK]${NC} $*"; }
warn() { echo -e "${YEL}[WARN]${NC} $*"; }
fail() {
  echo -e "${RED}[FAIL]${NC} $*"
  if command -v docker >/dev/null 2>&1; then
    echo "--- 最近 compose logs（摘要）---"
    (cd "$DEPLOY_DIR" && docker compose logs --tail=40 2>/dev/null) || true
  fi
  exit 1
}

echo "=== drawing-intelligence 栈验收 ==="
echo "Gateway 基址: $BASE"
echo "Deploy 目录:  $DEPLOY_DIR"
echo "产品根:       $PRODUCT_ROOT"
echo "LICENSE_ENABLED=${LICENSE_ENABLED:-false}"
echo

if command -v docker >/dev/null 2>&1; then
  echo "--- docker compose ps ---"
  (cd "$DEPLOY_DIR" && docker compose ps) || fail "docker compose ps 失败"
  echo
fi

TEXT_EXTRACT_PORT="${TEXT_EXTRACT_HOST_PORT:-8070}"
DIMENSION_PORT="${DIMENSION_HOST_PORT:-8068}"
ORIENTATION_PORT="${ORIENTATION_HOST_PORT:-8069}"
AUDIT_MODEL_PORT="${AUDIT_MODEL_HOST_PORT:-8071}"
CONFIG_SCHEMA_PORT="${CONFIG_SCHEMA_HOST_PORT:-8072}"
STANDARD_PORT="${STANDARD_HOST_PORT:-8073}"
AUDIT_ENGINE_PORT="${AUDIT_ENGINE_HOST_PORT:-8075}"

host="${BASE#*://}"
host="${host%%/*}"
host="${host%%:*}"
scheme="${BASE%%://*}"
GATEWAY_BASE="$BASE"

PORTS=(
  "$GW_PORT"
  "$DIMENSION_PORT"
  "$ORIENTATION_PORT"
  "$TEXT_EXTRACT_PORT"
  "$AUDIT_MODEL_PORT"
  "$CONFIG_SCHEMA_PORT"
  "$STANDARD_PORT"
  "$AUDIT_ENGINE_PORT"
)

for port in "${PORTS[@]}"; do
  url="${scheme}://${host}:${port}/health"
  body="$(curl -sf --connect-timeout 5 --max-time 15 "$url" 2>/dev/null)" || fail "$url 不可达（端口冲突时改 deploy/.env 对应 *_HOST_PORT）"
  if echo "$body" | grep -q '"status"'; then
    ok "$url"
  else
    fail "$url 响应异常: ${body:0:120}"
  fi
done

meta_url="${GATEWAY_BASE}/api/meta"
meta="$(curl -sf --connect-timeout 5 --max-time 15 "$meta_url" 2>/dev/null)" || fail "$meta_url 不可达"
ok "$meta_url 返回 JSON（${#meta} bytes）"

rules_url="${GATEWAY_BASE}/api/rules"
rules_code="$(curl -s -o /dev/null -w "%{http_code}" --connect-timeout 5 "$rules_url" 2>/dev/null || echo "000")"
if [[ "$rules_code" == "200" ]]; then
  ok "$rules_url HTTP 200"
else
  echo "警告: $rules_url HTTP $rules_code（无规则或 gateway 未就绪）"
fi

# DEK 小服务（独立 compose；加密权重必需）
DEK_PORT="${MODEL_LICENSE_HOST_PORT:-8010}"
dek_url="http://127.0.0.1:${DEK_PORT}/healthz"
if curl -sf --connect-timeout 3 --max-time 8 "$dek_url" >/dev/null 2>&1; then
  ok "$dek_url （Model License Server）"
else
  warn "$dek_url 不可达：版面/符号 .pt.enc 加载会失败。"
  warn "请先启动: cd <仓库>/license_server/deploy && docker compose up -d"
  warn "端口占用则改 MODEL_LICENSE_HOST_PORT，并同步审图 .env 的 MODEL_LICENSE_SERVER"
fi

echo
ok "自动化验收通过。建议继续手工：Demo 上传图纸跑 1 条审核任务。"
echo "详见: deploy/MIGRATION_VERIFY.md §5"
