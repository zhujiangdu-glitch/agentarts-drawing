#!/usr/bin/env bash
# 部署前置检查：Docker、端口占用、提示如何改 .env
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=_paths.sh
source "${SCRIPT_DIR}/_paths.sh"
cd "${DEPLOY_DIR}"

if [[ -f "${DEPLOY_DIR}/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "${DEPLOY_DIR}/.env"
  set +a
fi

RED='\033[0;31m'
GREEN='\033[0;32m'
YEL='\033[0;33m'
NC='\033[0m'
ok() { echo -e "${GREEN}[OK]${NC} $*"; }
warn() { echo -e "${YEL}[WARN]${NC} $*"; }
fail() { echo -e "${RED}[FAIL]${NC} $*"; }

echo "=== 部署前置检查 ==="
echo "产品根: ${PRODUCT_ROOT}"
echo

need=0
if command -v docker >/dev/null 2>&1; then
  ok "docker: $(docker --version | head -1)"
else
  fail "未安装 Docker"
  need=1
fi
if docker compose version >/dev/null 2>&1; then
  ok "docker compose: $(docker compose version | head -1)"
else
  fail "需要 Docker Compose v2"
  need=1
fi

# name -> default host port -> .env 变量
declare -a CHECKS=(
  "gateway|8080|GATEWAY_HOST_PORT"
  "redis|6379|REDIS_HOST_PORT"
  "dimension|8068|DIMENSION_HOST_PORT"
  "orientation|8069|ORIENTATION_HOST_PORT"
  "text-extract|8070|TEXT_EXTRACT_HOST_PORT"
  "audit-model|8071|AUDIT_MODEL_HOST_PORT"
  "config-schema|8072|CONFIG_SCHEMA_HOST_PORT"
  "standard|8073|STANDARD_HOST_PORT"
  "audit-engine|8075|AUDIT_ENGINE_HOST_PORT"
  "license-server(DEK)|8010|MODEL_LICENSE_HOST_PORT"
)

port_busy() {
  local p="$1"
  if command -v ss >/dev/null 2>&1; then
    ss -tlnH 2>/dev/null | grep -qE ":${p}[[:space:]]" && return 0
  fi
  if command -v python3 >/dev/null 2>&1; then
    python3 - "$p" <<'PY'
import socket, sys
p=int(sys.argv[1])
s=socket.socket()
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
try:
    s.bind(("0.0.0.0", p))
except OSError:
    sys.exit(0)
s.close()
sys.exit(1)
PY
    return $?
  fi
  return 1
}

echo
echo "--- 宿主机端口 ---"
busy=0
for item in "${CHECKS[@]}"; do
  IFS='|' read -r name def var <<<"$item"
  val="${!var:-}"
  port="${val:-$def}"
  if port_busy "$port"; then
    warn "${name}  宿主机 :${port} 已被占用"
    if [[ "$name" == "license-server(DEK)" ]]; then
      echo "       处理：在 license_server/deploy/.env 设置 MODEL_LICENSE_HOST_PORT=空闲端口"
      echo "       例：MODEL_LICENSE_HOST_PORT=18010"
      echo "       并同步审图 deploy/.env：MODEL_LICENSE_SERVER=http://host.docker.internal:<新端口>"
    else
      echo "       处理：在 deploy/.env 设置 ${var}=空闲端口（容器内端口不变）"
      echo "       例：${var}=$((port + 10))"
      if [[ "$name" == "gateway" ]]; then
        echo "       浏览器改访问 http://<机IP>:<新端口> ；verify_stack.sh 传入该基址"
      fi
    fi
    busy=1
  else
    ok "${name}  :${port} 空闲（或本栈将使用）"
  fi
done

echo
echo "--- 出厂开关 ---"
echo "  LICENSE_ENABLED=${LICENSE_ENABLED:-false}  （公司许可；false=不连 LicServer）"
echo "  登录：pipeline_all/config/login.yaml  出厂 enabled=false"
echo "  DEK：须另起 license_server（默认 :8010），与上表冲突时改 MODEL_LICENSE_HOST_PORT"
echo

if [[ "$need" -ne 0 ]]; then
  fail "前置条件不满足"
  exit 1
fi
if [[ "$busy" -ne 0 ]]; then
  warn "存在端口占用。若占用方不是本 Compose 栈，请改 .env 后再 up；"
  warn "若就是本机已在跑的审图/开发栈，先 docker compose down 或停本地 run_local_stack。"
  exit 2
fi
ok "前置检查通过"
