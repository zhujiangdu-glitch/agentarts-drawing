#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH="$(dirname "$PWD"):${PYTHONPATH:-}"
exec python -m config_schema_service 2>&1 | while IFS= read -r line; do printf '[config-schema] %s\n' "$line"; done
