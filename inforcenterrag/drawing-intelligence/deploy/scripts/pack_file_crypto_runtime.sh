#!/usr/bin/env bash
# =============================================================================
# pack_file_crypto_runtime.sh —— 旁路解密运行时（Python + 脚本；无需 Java/Maven）
#
# 核心：现场用厂商 filelock900_test（+ so/lic）；本包只提供 HTTP 包装。
# 不打包：客户 .so / .dat / filelock900_test 二进制。
#
# 产出：drawing-migrate-file-crypto-runtime.tar.gz
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=_paths.sh
source "${SCRIPT_DIR}/_paths.sh"

OUT_DIR="${OUT_DIR:-/tmp/drawing-release}"
CRYPTO_ROOT="${DEPLOY_DIR}/file-crypto-service"
STAGE="$(mktemp -d /tmp/drawing-file-crypto-pack.XXXXXX)"
trap 'rm -rf "${STAGE}"' EXIT

if [[ ! -d "${CRYPTO_ROOT}/python" ]]; then
  echo "错误: 缺少 ${CRYPTO_ROOT}/python" >&2
  exit 1
fi

mkdir -p "${OUT_DIR}"
echo "==> pack_file_crypto_runtime → ${OUT_DIR}"

DST="${STAGE}/file-crypto-service"
mkdir -p "${DST}/python" "${DST}/scripts" "${DST}/conf"
cp -a "${CRYPTO_ROOT}/python/." "${DST}/python/"
cp -a "${CRYPTO_ROOT}/scripts/." "${DST}/scripts/"
cp -a "${CRYPTO_ROOT}/conf/." "${DST}/conf/" 2>/dev/null || true
cp -a "${CRYPTO_ROOT}/README.md" "${DST}/" 2>/dev/null || true
if ls "${CRYPTO_ROOT}"/*点检*.md >/dev/null 2>&1; then
  cp -a "${CRYPTO_ROOT}"/*点检*.md "${DST}/"
fi
# 可选：旧 Java jar（默认不打，减小包体；需要时 INCLUDE_JAVA_LEGACY=1）
if [[ "${INCLUDE_JAVA_LEGACY:-0}" == "1" ]] && ls "${CRYPTO_ROOT}"/target/file-crypto-service-*.jar >/dev/null 2>&1; then
  mkdir -p "${DST}/target"
  JAR="$(ls -1 "${CRYPTO_ROOT}"/target/file-crypto-service-*.jar | grep -v '\.original$' | head -1)"
  cp -a "${JAR}" "${DST}/target/"
  echo "    附带 legacy jar=$(basename "${JAR}")"
fi

tar -czf "${OUT_DIR}/drawing-migrate-file-crypto-runtime.tar.gz" -C "${STAGE}" file-crypto-service
echo "    OK drawing-migrate-file-crypto-runtime.tar.gz ($(du -h "${OUT_DIR}/drawing-migrate-file-crypto-runtime.tar.gz" | awk '{print $1}'))"
echo "    运行时=Python(stdlib)；现场自备 filelock900_test + libfilelock900.so + lic"
