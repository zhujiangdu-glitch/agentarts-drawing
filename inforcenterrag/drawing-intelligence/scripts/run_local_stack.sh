#!/usr/bin/env bash
# 本机开发：一键起审图相关进程（多终端也可按 DEVELOPMENT.md 分窗启动）
# 用法：在产品根执行  ./scripts/run_local_stack.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PA="$ROOT/pipeline_all"
export PYTHONPATH="${PA}:${PYTHONPATH:-}"
cd "$PA"

mkdir -p "$ROOT/logs/local"

echo "[local] 产品根: $ROOT"
echo "[local] PYTHONPATH=$PYTHONPATH"

# 本机有 NVIDIA 时默认走 GPU（Layout/OCR）；LLM/VLM 仍为远程 API
if [[ -z "${INFERENCE_DEVICE:-}" ]] && command -v nvidia-smi >/dev/null 2>&1; then
  if nvidia-smi -L >/dev/null 2>&1; then
    export INFERENCE_DEVICE=gpu
    echo "[local] INFERENCE_DEVICE=gpu（可用 INFERENCE_DEVICE=cpu 强制 CPU）"
  fi
fi

# Redis 探测 host/port 来自 shared.yaml（read_stack_ports.py）
_py=python3
command -v python3 >/dev/null 2>&1 || _py=python
export PIPELINE_ALL="$PA"
eval "$("${_py}" "$ROOT/scripts/read_stack_ports.py" --format shell)"
: "${REDIS_HOST:=127.0.0.1}" "${REDIS_PORT:=6379}"

_redis_ok() {
  if command -v redis-cli >/dev/null 2>&1; then
    if redis-cli -h "${REDIS_HOST}" -p "${REDIS_PORT}" ping 2>/dev/null | grep -qi PONG; then
      return 0
    fi
  fi
  for py in python3 python; do
    if command -v "$py" >/dev/null 2>&1; then
      if "$py" -c "import socket; s=socket.create_connection(('${REDIS_HOST}',int('${REDIS_PORT}')),2); s.close()" 2>/dev/null; then
        return 0
      fi
      break
    fi
  done
  if command -v ss >/dev/null 2>&1; then
    ss -ltn 2>/dev/null | grep -qE "[:.]${REDIS_PORT}[[:space:]]" && return 0
  elif command -v nc >/dev/null 2>&1; then
    nc -z -w 2 "${REDIS_HOST}" "${REDIS_PORT}" 2>/dev/null && return 0
  fi
  return 1
}
if _redis_ok; then
  echo "[local] Redis ${REDIS_HOST}:${REDIS_PORT} 可达"
else
  echo "[local] 警告: Redis 未响应 (${REDIS_HOST}:${REDIS_PORT})。ARQ Worker 需要 Redis。" >&2
  echo "[local]   可启动: redis-server  或  docker run -d --name redis -p ${REDIS_PORT}:6379 redis:7-alpine" >&2
  if command -v docker >/dev/null 2>&1 && docker ps --format '{{.Names}} {{.Ports}}' 2>/dev/null | grep -qiE 'redis'; then
    echo "[local]   提示: 检测到 Docker 中有 redis 相关容器，请确认已映射 -p ${REDIS_PORT}:6379" >&2
  fi
fi

start_bg() {
  local name="$1"
  shift
  # 跳过已占用的常见端口，避免「看似启动成功、实则绑端口失败」
  case "$name" in
    text-extract) _port="${PORT_TEXT_EXTRACT}" ;;
    dimension) _port="${PORT_DIMENSION}" ;;
    orientation) _port="${PORT_ORIENTATION}" ;;
    audit-model) _port="${PORT_AUDIT_MODEL}" ;;
    audit-engine) _port="${PORT_AUDIT_ENGINE}" ;;
    config-schema) _port="${PORT_CONFIG_SCHEMA}" ;;
    standard) _port="${PORT_STANDARD}" ;;
    gateway) _port="${PORT_GATEWAY}" ;;
    eval-console) _port="${PORT_EVAL_CONSOLE}" ;;
    cell-viz) _port="${PORT_CELL_VIZ}" ;;
    prt-cell-viz) _port="${PORT_PRT_CELL_VIZ}" ;;
    *) _port="" ;;
  esac
  _py=python3
  command -v python3 >/dev/null 2>&1 || _py=python
  if [[ -n "${_port}" ]] && ${_py} -c "import socket; s=socket.socket(); r=s.connect_ex(('127.0.0.1',int('${_port}'))); s.close(); raise SystemExit(0 if r==0 else 1)" 2>/dev/null; then
    echo "[local] 跳过 $name：端口 ${_port} 已在监听（请先执行 scripts/stop_local_stack.sh）"
    return 0
  fi
  echo "[local] 启动 $name → logs/local/${name}.log"
  nohup "$@" >>"$ROOT/logs/local/${name}.log" 2>&1 &
  echo $! >"$ROOT/logs/local/${name}.pid"
  sleep 0.4
}

echo "[local] 端口（来自配置文件）: gateway=${PORT_GATEWAY} text-extract=${PORT_TEXT_EXTRACT} dimension=${PORT_DIMENSION} eval-console=${PORT_EVAL_CONSOLE} redis=${REDIS_HOST}:${REDIS_PORT}"

# 登录模块依赖 pyodbc（查 InforCenter USERINFO）；缺包时网关能起但登录必失败
if ! ${_py} -c "import pyodbc" 2>/dev/null; then
  echo "[local] 警告: 当前 Python 未安装 pyodbc，登录会报「连接数据库失败」。" >&2
  echo "[local]   请执行: ${_py} -m pip install 'pyodbc>=5.0.0'" >&2
  echo "[local]   （亦见 pipeline_all/drawing_review_service/requirements.txt）" >&2
fi

# dwg_text.debug.cell_viz_enabled → 是否随栈启动 8092 cell 可视化
_read_cell_viz_enabled() {
  "${_py}" - <<'PY' 2>/dev/null || echo "false"
import os
import sys
from pathlib import Path

pa = Path(os.environ["PIPELINE_ALL"])
sys.path.insert(0, str(pa))
os.chdir(pa)

from text_extract_service.config.loader import load_config

cfg = load_config()
debug = (cfg.raw.get("dwg_text") or {}).get("debug") or {}
print("true" if debug.get("cell_viz_enabled") else "false")
PY
}

CELL_VIZ_ENABLED="$(_read_cell_viz_enabled)"
echo "[local] dwg_text.debug.cell_viz_enabled=${CELL_VIZ_ENABLED}（:${PORT_CELL_VIZ} DWG cell 可视化）"

_read_prt_cell_viz_enabled() {
  "${_py}" - <<'PY' 2>/dev/null || echo "false"
import os
import sys
from pathlib import Path

pa = Path(os.environ["PIPELINE_ALL"])
sys.path.insert(0, str(pa))
os.chdir(pa)

from text_extract_service.config.loader import load_config

cfg = load_config()
debug = (cfg.raw.get("prt_text") or {}).get("debug") or {}
print("true" if debug.get("cell_viz_enabled") else "false")
PY
}

PRT_CELL_VIZ_ENABLED="$(_read_prt_cell_viz_enabled)"
echo "[local] prt_text.debug.cell_viz_enabled=${PRT_CELL_VIZ_ENABLED}（:${PORT_PRT_CELL_VIZ} PRT cell 可视化）"

start_bg text-extract          ${_py} -m text_extract_service
start_bg text-extract-worker   ${_py} -m text_extract_service.workers
start_bg dimension             ${_py} -m dimension_service.serve
start_bg dimension-worker      ${_py} -m dimension_service.workers
start_bg orientation           ${_py} -m orientation_service.serve
start_bg audit-model           ${_py} -m audit_model_service
start_bg audit-engine          ${_py} -m audit_engine_service
start_bg config-schema         ${_py} -m config_schema_service
start_bg standard              ${_py} -m standard_service
start_bg gateway               ${_py} -m drawing_review_service.cli serve
start_bg gateway-worker        ${_py} -m drawing_review_service.cli worker

_read_recognition_enabled() {
  "${_py}" - <<'PY' 2>/dev/null || echo "false"
import os, sys
from pathlib import Path
pa = Path(os.environ["PIPELINE_ALL"])
sys.path.insert(0, str(pa))
os.chdir(pa)
from drawing_review_service.config import load_config
cfg = load_config()
print("true" if cfg.recognition_enabled else "false")
PY
}
RECOGNITION_ENABLED="$(_read_recognition_enabled)"
if [[ "${RECOGNITION_ENABLED}" == "true" ]]; then
  start_bg recognition-worker  ${_py} -m drawing_review_service.recognition
else
  echo "[local] 跳过 recognition-worker：config recognition.enabled=false"
fi

start_bg eval-console          ${_py} -m eval_console_service

if [[ "${CELL_VIZ_ENABLED}" == "true" ]]; then
  start_bg cell-viz            ${_py} -m text_extract_service.dwg_text.debug.cell_viz.cli serve --host 0.0.0.0
else
  echo "[local] 跳过 cell-viz：config dwg_text.debug.cell_viz_enabled=false"
fi

if [[ "${PRT_CELL_VIZ_ENABLED}" == "true" ]]; then
  start_bg prt-cell-viz        ${_py} -m text_extract_service.prt_text.debug.cell_viz.cli serve --host 0.0.0.0
else
  echo "[local] 跳过 prt-cell-viz：config prt_text.debug.cell_viz_enabled=false"
fi

echo
echo "[local] 健康检查关键服务…"
_health_ok=1
for _pair in "text-extract:${PORT_TEXT_EXTRACT}" "gateway:${PORT_GATEWAY}" "eval-console:${PORT_EVAL_CONSOLE}"; do
  _name="${_pair%%:*}"
  _port="${_pair##*:}"
  _ok=0
  for _i in 1 2 3 4 5 6 7 8 9 10; do
    if ${_py} -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:${_port}/health', timeout=1).read()" 2>/dev/null; then
      echo "[local] OK ${_name} :${_port}"
      _ok=1
      break
    fi
    sleep 0.5
  done
  if [[ "${_ok}" -ne 1 ]]; then
    echo "[local] 警告: ${_name} :${_port} 健康检查失败（见 logs/local/${_name}.log）" >&2
    _health_ok=0
  fi
done
if [[ "${_health_ok}" -ne 1 ]]; then
  echo "[local] 部分服务未就绪；结构化校验依赖 text-extract:${PORT_TEXT_EXTRACT}。" >&2
fi

echo
echo "[local] 已后台启动。Demo: http://127.0.0.1:${PORT_GATEWAY}/"
echo "[local] 量化实验: http://127.0.0.1:${PORT_EVAL_CONSOLE}/"
if [[ "${CELL_VIZ_ENABLED}" == "true" ]]; then
  echo "[local] DWG cell 可视化: http://127.0.0.1:${PORT_CELL_VIZ}/"
fi
if [[ "${PRT_CELL_VIZ_ENABLED}" == "true" ]]; then
  echo "[local] PRT cell 可视化: http://127.0.0.1:${PORT_PRT_CELL_VIZ}/"
fi
echo "[local] 方向校正 orientation: http://127.0.0.1:${PORT_ORIENTATION}/health"
echo "[local] 代码审核 audit-engine: http://127.0.0.1:${PORT_AUDIT_ENGINE}/health"
echo "[local] 日志目录: $ROOT/logs/local/"
echo "[local] 停止: $ROOT/scripts/stop_local_stack.sh"
