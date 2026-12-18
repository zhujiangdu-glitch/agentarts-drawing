#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH="$(dirname "$PWD"):${PYTHONPATH:-}"
exec python -m text_extract_service.workers 2>&1 | while IFS= read -r line; do printf '[worker] %s\n' "$line"; done
