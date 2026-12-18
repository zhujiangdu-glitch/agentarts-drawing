#!/usr/bin/env bash
# 启动旁路解密服务
# 默认：Python + 厂商 filelock900_test（无需 Java）
# 兼容：FILE_CRYPTO_RUNTIME=java 仍可走旧 jar
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

export FILE_CRYPTO_MODE="${FILE_CRYPTO_MODE:-${FENGCHAO_DECRYPT_MODE:-mock}}"
export FILE_CRYPTO_PORT="${FILE_CRYPTO_PORT:-${FENGCHAO_DECRYPT_PORT:-18074}}"
export FILE_CRYPTO_OUT="${FILE_CRYPTO_OUT:-${FENGCHAO_DECRYPT_OUT:-/var/tmp/file-crypto/out}}"
export FILE_CRYPTO_UPLOAD="${FILE_CRYPTO_UPLOAD:-${FENGCHAO_DECRYPT_UPLOAD:-/var/tmp/file-crypto/upload}}"
RUNTIME="${FILE_CRYPTO_RUNTIME:-python}"

# 可选：从 conf/application-local.env 加载（KEY=VALUE）
if [[ -f "$ROOT/conf/application-local.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT/conf/application-local.env"
  set +a
fi

mkdir -p "$FILE_CRYPTO_OUT" "$FILE_CRYPTO_UPLOAD"

if [[ "$RUNTIME" == "java" ]]; then
  JAR="$(ls -1 "$ROOT"/target/file-crypto-service-*.jar 2>/dev/null | grep -v '\.original$' | head -1 || true)"
  if [[ -z "${JAR}" ]]; then
    echo "[run] jar 不存在，先执行 scripts/package.sh 或改用默认 Python 运行时" >&2
    exit 1
  fi
  EXTRA=()
  if [[ -f "$ROOT/conf/application-local.yml" ]]; then
    EXTRA+=(--spring.config.additional-location="optional:file:$ROOT/conf/application-local.yml")
  fi
  echo "[run] runtime=java mode=${FILE_CRYPTO_MODE} port=${FILE_CRYPTO_PORT}"
  exec java -jar "$JAR" "${EXTRA[@]}" "$@"
fi

PY="${PYTHON:-python3}"
if ! command -v "$PY" >/dev/null 2>&1; then
  echo "[run] 未找到 python3。蜂巢机一般自带；或安装 python3，或 FILE_CRYPTO_RUNTIME=java" >&2
  exit 1
fi

echo "[run] runtime=python mode=${FILE_CRYPTO_MODE} port=${FILE_CRYPTO_PORT} cli=${FILE_CRYPTO_CLI:-}"
exec "$PY" "$ROOT/python/server.py" "$@"
