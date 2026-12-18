#!/usr/bin/env bash
# 停止 run_local_stack.sh 启动的本机进程（HTTP 服务 + ARQ worker）
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PIDDIR="$ROOT/logs/local"

_kill_pid() {
  local pid="$1"
  [[ -n "${pid:-}" ]] || return 0
  kill -0 "$pid" 2>/dev/null || return 0
  kill "$pid" 2>/dev/null || true
  local i
  for i in 1 2 3 4 5 6 7 8; do
    kill -0 "$pid" 2>/dev/null || return 0
    sleep 0.25
  done
  kill -9 "$pid" 2>/dev/null || true
}

# 先杀子进程再杀父进程（spawn worker 父死子成 PPID=1 孤儿后，仅靠 cmdline 难匹配）
_kill_tree() {
  local pid="$1"
  [[ -n "${pid:-}" ]] || return 0
  local c
  for c in $(pgrep -P "$pid" 2>/dev/null || true); do
    _kill_tree "$c"
  done
  _kill_pid "$pid"
}

# 残留的 multiprocessing.spawn 子进程（cmdline 不含 text_extract_service.workers）
_kill_orphan_spawn_workers() {
  local pid cwd cmd
  for pid in $(pgrep -f 'multiprocessing.spawn import spawn_main' 2>/dev/null || true); do
    cwd="$(readlink -f "/proc/${pid}/cwd" 2>/dev/null || true)"
    cmd="$(tr '\0' ' ' < "/proc/${pid}/cmdline" 2>/dev/null || true)"
    # 仅清理本产品目录下拉起的 spawn（避免误杀无关实验）
    if [[ "${cwd}" == *"/drawing-intelligence/"* ]] \
      || [[ "${cmd}" == *"drawing-intelligence"* ]] \
      || [[ "${cwd}" == *"/pipeline_all"* ]]; then
      echo "[stop] 停止孤儿 spawn worker pid=${pid}"
      _kill_pid "$pid"
    fi
  done
}

echo "[stop] 产品根: $ROOT"

_py=python3
command -v python3 >/dev/null 2>&1 || _py=python
export PIPELINE_ALL="$ROOT/pipeline_all"
eval "$("${_py}" "$ROOT/scripts/read_stack_ports.py" --format shell 2>/dev/null)" || ALL_PORTS="8070 8068 8069 8071 8075 8072 8073 8080 8091 8092 8093"

# 1) pid 文件记录的进程（含 worker）
if [[ -d "$PIDDIR" ]]; then
  for f in "$PIDDIR"/*.pid; do
    [[ -f "$f" ]] || continue
    name="$(basename "$f" .pid)"
    pid="$(cat "$f" 2>/dev/null || true)"
    if [[ -n "${pid:-}" ]] && kill -0 "$pid" 2>/dev/null; then
      echo "[stop] 停止 $name pid=$pid（含子进程）"
      _kill_tree "$pid"
    fi
    rm -f "$f"
  done
else
  echo "[stop] 无 logs/local pid 目录"
fi

# 2) 按端口清理 HTTP 服务（pid 文件丢失时仍能关掉）
read -r -a PORTS <<< "${ALL_PORTS}"
for port in "${PORTS[@]}"; do
  if ! command -v lsof >/dev/null 2>&1; then
    break
  fi
  pids="$(lsof -t -iTCP:"$port" -sTCP:LISTEN 2>/dev/null || true)"
  for pid in $pids; do
    echo "[stop] 停止端口 $port 监听 pid=$pid"
    _kill_tree "$pid"
  done
done

# 3) 按命令行清理 worker（通常不占固定端口）
# 注意：本机常为 python3 -m …，勿只写 python -m（否则残留 worker 继续抢 Redis 任务）
if command -v pgrep >/dev/null 2>&1; then
  for pat in \
    "text_extract_service.workers" \
    "dimension_service.workers" \
    "drawing_review_service.cli worker" \
    "drawing_review_service.recognition" \
    "drawing_review_service.cli serve" \
    "text_extract_service$" \
    "dimension_service.serve" \
    "orientation_service.serve" \
    "audit_model_service" \
    "audit_engine_service" \
    "config_schema_service" \
    "standard_service$" \
    "eval_console_service" \
    "text_extract_service.dwg_text.debug.cell_viz.cli" \
    "text_extract_service.prt_text.debug.cell_viz.cli"
  do
    pids="$(pgrep -f "$pat" 2>/dev/null || true)"
    for pid in $pids; do
      echo "[stop] 停止进程 ($pat) pid=$pid（含子进程）"
      _kill_tree "$pid"
    done
  done
fi

# 4) 清理已成 PPID=1 的 spawn 孤儿（占 GPU 显存的常见来源）
_kill_orphan_spawn_workers

echo "[stop] 完成。若仍有残留: pgrep -af 'drawing_review_service|text_extract_service|dimension_service|orientation_service|audit_model|audit_engine|config_schema|standard_service|eval_console|spawn_main'"
echo "[stop] 显存仍占用时: nvidia-smi → 对残留 python3 进程 kill"
