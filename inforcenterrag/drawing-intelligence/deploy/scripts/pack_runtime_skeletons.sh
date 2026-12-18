#!/usr/bin/env bash
# =============================================================================
# pack_runtime_skeletons.sh —— 打 DEK / 算力仓 / 业务侧「运行骨架」（挂载目录）
#
# 镜像 tar 只管程序；本脚本打的是 compose 要挂的宿主机目录，现场解压即可起服务。
#
# 产出（默认写到 OUT_DIR）：
#   drawing-migrate-license-runtime.tar.gz   # license_server 目录树
#   drawing-migrate-ai-model-runtime.tar.gz  # ai-model-service（含 model_weights，不含 models_cache）
#   drawing-migrate-product-config.tar.gz    # 业务 compose 必需的 pipeline_all 挂载文件
#
# 用法：
#   cd drawing-intelligence/deploy
#   OUT_DIR=/tmp/drawing-release bash scripts/pack_runtime_skeletons.sh
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=_paths.sh
source "${SCRIPT_DIR}/_paths.sh"

OUT_DIR="${OUT_DIR:-/tmp/drawing-release}"
INFOR_ROOT="$(cd "${PRODUCT_ROOT}/.." && pwd)"
LICENSE_ROOT="${INFOR_ROOT}/license_server"
AI_ROOT="${INFOR_ROOT}/ai-model-service"
STAGE="$(mktemp -d /tmp/drawing-runtime-pack.XXXXXX)"
trap 'rm -rf "${STAGE}"' EXIT

mkdir -p "${OUT_DIR}"
echo "==> pack_runtime_skeletons → ${OUT_DIR}"

# ---------- 1) DEK license_server ----------
if [[ ! -d "${LICENSE_ROOT}/deploy" ]]; then
  echo "错误: 缺少 ${LICENSE_ROOT}/deploy" >&2
  exit 1
fi
LIC_STAGE="${STAGE}/license_server"
mkdir -p "${LIC_STAGE}"
# deploy（排除本机 .env）
rsync -a --exclude='.env' "${LICENSE_ROOT}/deploy/" "${LIC_STAGE}/deploy/"
# 配置与密钥（演示/出厂用开发密钥；客户可轮换）
cp -a "${LICENSE_ROOT}/config.yaml" "${LIC_STAGE}/"
mkdir -p "${LIC_STAGE}/keys" "${LIC_STAGE}/data"
cp -a "${LICENSE_ROOT}/keys/." "${LIC_STAGE}/keys/" 2>/dev/null || true
# 空 store 亦可；有现成 demo store 则带上（与 master_key 匹配）
if [[ -f "${LICENSE_ROOT}/data/license_store.json" ]]; then
  cp -a "${LICENSE_ROOT}/data/license_store.json" "${LIC_STAGE}/data/"
fi
touch "${LIC_STAGE}/data/.gitkeep"
tar -czf "${OUT_DIR}/drawing-migrate-license-runtime.tar.gz" -C "${STAGE}" license_server
echo "    OK drawing-migrate-license-runtime.tar.gz ($(du -h "${OUT_DIR}/drawing-migrate-license-runtime.tar.gz" | awk '{print $1}'))"

# ---------- 2) ai-model-service（自研权重 + 编排；开源 cache 另包）----------
if [[ ! -d "${AI_ROOT}/deploy" ]]; then
  echo "错误: 缺少 ${AI_ROOT}/deploy" >&2
  exit 1
fi
if [[ ! -f "${AI_ROOT}/model_weights/registry.yaml" ]]; then
  echo "错误: 缺少 ${AI_ROOT}/model_weights/registry.yaml" >&2
  exit 1
fi
AI_STAGE="${STAGE}/ai-model-service"
mkdir -p "${AI_STAGE}"
rsync -a \
  --exclude='.env' \
  --exclude='logs/' \
  --exclude='**/__pycache__/' \
  "${AI_ROOT}/deploy/" "${AI_STAGE}/deploy/"
mkdir -p "${AI_STAGE}/config" "${AI_STAGE}/keys" "${AI_STAGE}/models_cache" "${AI_STAGE}/logs"
cp -a "${AI_ROOT}/config/default.yaml" "${AI_STAGE}/config/"
cp -a "${AI_ROOT}/config/local.yaml.example" "${AI_STAGE}/config/"
# 出厂 local.yaml：容器内访问宿主机 DEK
cat > "${AI_STAGE}/config/local.yaml" <<'YAML'
# 出厂模板（可按现场改端口/账号）
model_license:
  server: "http://host.docker.internal:8010"
  username: "demo-customer"
  password: "demo-customer-pass"
  public_key: "keys/signing_public.pem"
YAML
cp -a "${AI_ROOT}/license.yaml" "${AI_STAGE}/"
cp -a "${AI_ROOT}/keys/signing_public.pem" "${AI_STAGE}/keys/"
# 自研权重（体积较大，必带）
rsync -a --exclude='**/__pycache__/' "${AI_ROOT}/model_weights/" "${AI_STAGE}/model_weights/"
# models_cache 占位（实体在 drawing-migrate-models.tar.gz）
touch "${AI_STAGE}/models_cache/.gitkeep"
tar -czf "${OUT_DIR}/drawing-migrate-ai-model-runtime.tar.gz" -C "${STAGE}" ai-model-service
echo "    OK drawing-migrate-ai-model-runtime.tar.gz ($(du -h "${OUT_DIR}/drawing-migrate-ai-model-runtime.tar.gz" | awk '{print $1}'))"

# ---------- 3) 业务侧 compose 挂载所需的最小 pipeline_all 文件 ----------
# 代码在 app 镜像内；宿主机只需 data（另包）+ 下列配置/空目录，否则 compose bind 失败
PROD_STAGE="${STAGE}/product_pipeline"
mkdir -p \
  "${PROD_STAGE}/pipeline_all/config/providers" \
  "${PROD_STAGE}/pipeline_all/keys" \
  "${PROD_STAGE}/pipeline_all/models_cache/paddlex" \
  "${PROD_STAGE}/pipeline_all/dimension_service/data"
cp -a "${PIPELINE_ALL}/config/model_license.yaml" "${PROD_STAGE}/pipeline_all/config/"
cp -a "${PIPELINE_ALL}/config/shared.local.yaml.example" "${PROD_STAGE}/pipeline_all/config/"
# 公司许可 + 登录（compose bind 必需；缺文件则 up 失败）
cp -a "${PIPELINE_ALL}/license.yaml" "${PROD_STAGE}/pipeline_all/"
cp -a "${PIPELINE_ALL}/config/login.yaml" "${PROD_STAGE}/pipeline_all/config/"
cp -a "${PIPELINE_ALL}/config/login.local.yaml.example" "${PROD_STAGE}/pipeline_all/config/"
# 出厂占位：关闭登录、空连接串；现场开启时覆盖为真实库（见 DELIVERY_HANDOFF §3.2⑥）
cat > "${PROD_STAGE}/pipeline_all/config/login.local.yaml" <<'YAML'
# 出厂占位（compose 挂载需要此文件）。开启登录时按 login.local.yaml.example 填写真实库。
database:
  type: SQLSERVER
  connection_string: "server=127.0.0.1;database=PLM;uid=sa;pwd="
  timeout: 15

login:
  enabled: false
  check_license: false
YAML
# 出厂 shared.local：Token 走 deploy/.env；这里只钉算力 URL + 提供商骨架
cat > "${PROD_STAGE}/pipeline_all/config/shared.local.yaml" <<'YAML'
# 出厂模板：Token 优先写 deploy/.env 的 LLM_API_TOKEN / VLM_API_TOKEN
_include:
  - providers/hoteamsoft.yaml

AI_MODEL_SERVICE_URL: http://host.docker.internal:8100
YAML
# providers（无密钥）
cp -a "${PIPELINE_ALL}/config/providers/." "${PROD_STAGE}/pipeline_all/config/providers/"
cp -a "${PIPELINE_ALL}/keys/signing_public.pem" "${PROD_STAGE}/pipeline_all/keys/"
touch "${PROD_STAGE}/pipeline_all/models_cache/paddlex/.gitkeep"
touch "${PROD_STAGE}/pipeline_all/dimension_service/data/.gitkeep"
tar -czf "${OUT_DIR}/drawing-migrate-product-config.tar.gz" -C "${PROD_STAGE}" pipeline_all
echo "    OK drawing-migrate-product-config.tar.gz ($(du -h "${OUT_DIR}/drawing-migrate-product-config.tar.gz" | awk '{print $1}'))"

echo "==> runtime 骨架打包完成"
ls -lh "${OUT_DIR}"/drawing-migrate-*-runtime.tar.gz "${OUT_DIR}"/drawing-migrate-product-config.tar.gz
