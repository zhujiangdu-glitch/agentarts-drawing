#!/usr/bin/env bash
# mock 模式冒烟：health / ready / inspect / decrypt
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${FILE_CRYPTO_PORT:-${FENGCHAO_DECRYPT_PORT:-18074}}"
BASE="http://127.0.0.1:${PORT}"
TMP="$(mktemp -d /var/tmp/file-crypto-smoke.XXXXXX)"
cleanup() { rm -rf "$TMP"; }
trap cleanup EXIT

echo "hello-fengchao-decrypt" > "$TMP/plain.txt"
echo "secret-bytes" > "$TMP/demo.dwg.cdgenc"

echo "[smoke] GET /health"
curl -fsS "$BASE/health" | tee "$TMP/health.json"
echo
echo "[smoke] GET /v1/ready"
curl -fsS "$BASE/v1/ready" | tee "$TMP/ready.json"
echo
echo "[smoke] POST /v1/inspect plain"
curl -fsS -X POST -F "path=$TMP/plain.txt" "$BASE/v1/inspect" | tee "$TMP/insp_plain.json"
echo
echo "[smoke] POST /v1/inspect mock-enc"
curl -fsS -X POST -F "path=$TMP/demo.dwg.cdgenc" "$BASE/v1/inspect" | tee "$TMP/insp_enc.json"
echo
OUT="$TMP/out.dwg"
echo "[smoke] POST /v1/decrypt"
curl -fsS -X POST -H 'Content-Type: application/json' \
  -d "{\"path\":\"$TMP/demo.dwg.cdgenc\",\"output_path\":\"$OUT\"}" \
  "$BASE/v1/decrypt" | tee "$TMP/dec.json"
echo
test -f "$OUT"
echo "[smoke] OK"
