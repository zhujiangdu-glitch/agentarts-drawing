#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH="$(dirname "$PWD"):${PYTHONPATH:-}"
exec python -m standard_service 2>&1 | while IFS= read -r line; do printf '[standard] %s\n' "$line"; done
