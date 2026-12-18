#!/usr/bin/env bash
# =============================================================================
# pack_models_cache.sh —— 打包开源 PaddleX 权重（与镜像分开发货）
#
# 真相源：ai-model-service/models_cache（compose 挂卷目录）
# 若为空，会尝试从 pipeline_all/models_cache 同步一份（兼容旧预热路径）
#
# 出厂必含（与 ai-model default.yaml 对齐）：
#   PP-OCRv5_mobile_det / PP-OCRv5_mobile_rec
#   PP-OCRv5_server_det
#   PP-DocLayout-L
#   PP-LCNet_x1_0_doc_ori   # 方向分类；缺则警告（可现场再拉）
#
# 用法：
#   bash scripts/pack_models_cache.sh [/tmp/drawing-migrate-models.tar.gz]
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=_paths.sh
source "${SCRIPT_DIR}/_paths.sh"

INFOR_ROOT="$(cd "${PRODUCT_ROOT}/.." && pwd)"
AI_ROOT="${INFOR_ROOT}/ai-model-service"
CACHE="${AI_ROOT}/models_cache"
LEGACY="${PIPELINE_ALL}/models_cache"
OUT="${1:-/tmp/drawing-migrate-models.tar.gz}"

mkdir -p "${CACHE}/paddlex/official_models"

# 兼容：旧预热落在 pipeline_all 时，同步到算力仓
if [[ -d "${LEGACY}/paddlex/official_models" ]]; then
  if ! find "${CACHE}/paddlex/official_models" -mindepth 1 -maxdepth 1 -type d 2>/dev/null | head -1 | grep -q .; then
    echo "==> 同步 ${LEGACY}/paddlex → ${CACHE}/paddlex"
    rsync -a "${LEGACY}/paddlex/" "${CACHE}/paddlex/"
  fi
fi

REQUIRED=(
  PP-OCRv5_mobile_det
  PP-OCRv5_mobile_rec
  PP-OCRv5_server_det
  PP-DocLayout-L
)
OPTIONAL=(
  PP-LCNet_x1_0_doc_ori
)

missing=0
for name in "${REQUIRED[@]}"; do
  if [[ ! -d "${CACHE}/paddlex/official_models/${name}" ]]; then
    echo "错误: 缺少必选模型 ${name}（目录 ${CACHE}/paddlex/official_models/${name}）" >&2
    echo "      请先在有网环境预热，或从已预热的 pipeline_all/models_cache 同步" >&2
    missing=1
  fi
done
if [[ "${missing}" -ne 0 ]]; then
  exit 1
fi

for name in "${OPTIONAL[@]}"; do
  if [[ ! -d "${CACHE}/paddlex/official_models/${name}" ]]; then
    echo "警告: 缺可选模型 ${name}（方向分类）；现场首次启动可能再下载" >&2
  fi
done

MANIFEST_TXT="${CACHE}/MANIFEST.txt"
{
  echo "source=ai-model-service/models_cache"
  echo "packed_at=$(date -u +%Y%m%dT%H%M%SZ)"
  echo "required_models=${REQUIRED[*]}"
  echo "optional_models=${OPTIONAL[*]}"
  echo "models_present:"
  find "${CACHE}/paddlex/official_models" -mindepth 1 -maxdepth 1 -type d -printf '  %f\n' | sort
} > "${MANIFEST_TXT}"

echo "==> 打包 ${CACHE} → ${OUT}"
mkdir -p "$(dirname "${OUT}")"
STAGE="$(mktemp -d /tmp/models-cache-pack.XXXXXX)"
trap 'rm -rf "${STAGE}"' EXIT
# 先拷到 staging，跳过容器预热产生的 root 杂目录（.nv / .modelscope 等）
rsync -a \
  --exclude='.nv/' \
  --exclude='.modelscope/' \
  --exclude='.cache/' \
  --exclude='.paddleocr/' \
  --exclude='.paddlex/' \
  "${CACHE}/" "${STAGE}/models_cache/"
tar -czf "${OUT}" -C "${STAGE}" models_cache
ls -lh "${OUT}"
echo "==> 现场解压: tar -xzf <models.tar.gz> -C <ai-model-service根目录>"
echo "    得到: …/ai-model-service/models_cache/paddlex/…"
