#!/usr/bin/env bash
# 打包可运行 jar（fat jar）
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

run_mvn() {
  if [[ -n "${MAVEN_HOME:-}" && -x "${MAVEN_HOME}/bin/mvn" ]]; then
    "${MAVEN_HOME}/bin/mvn" "$@"
  elif [[ -x /var/tmp/apache-maven-3.9.6/bin/mvn ]]; then
    /var/tmp/apache-maven-3.9.6/bin/mvn "$@"
  elif command -v mvn >/dev/null 2>&1; then
    mvn "$@"
  elif [[ -x "$ROOT/mvnw" ]]; then
    "$ROOT/mvnw" "$@"
  else
    echo "未找到 mvn。可安装 Maven，或下载到 /var/tmp/apache-maven-3.9.6" >&2
    exit 1
  fi
}

run_mvn -q -DskipTests package
JAR="$(ls -1 "$ROOT"/target/file-crypto-service-*.jar 2>/dev/null | grep -v '\.original$' | head -1)"
echo "[pack] ok: ${JAR}"
