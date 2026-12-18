#!/usr/bin/env bash
# 可选：交互 shell 调试时手动启用（服务进程已默认从 config 自动启用）
# 业务入口请依赖 models_cache.bootstrap + shared.yaml models_cache.enabled=true
_MODELS_CACHE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
_PIPELINE_ALL="$(cd "${_MODELS_CACHE_DIR}/.." && pwd)"
export PYTHONPATH="${_PIPELINE_ALL}${PYTHONPATH:+:}${PYTHONPATH:-}"
python -c "from models_cache.bootstrap import apply_models_cache, status; apply_models_cache(); import json; print(json.dumps(status(), ensure_ascii=False, indent=2))"
