#!/usr/bin/env bash
# 将 baseline 分支的最新提交同步（merge）到蜂巢专项分支并推送。
#
# 默认：
#   baseline = 2026/dev/RAG-9.7
#   target   = 2026/dev/RAG-9.7（蜂巢审图试用）   # 注意是全角括号（）
#
# 用法（在 drawing-intelligence 或 InforCenterRAG 仓库内均可）：
#   ./scripts/sync_baseline_to_fengchao.sh
#   ./scripts/sync_baseline_to_fengchao.sh --dry-run
#   ./scripts/sync_baseline_to_fengchao.sh --no-push
#   BASELINE_BRANCH=2026/dev/RAG-9.7 TARGET_BRANCH='2026/dev/RAG-9.7（蜂巢审图试用）' ./scripts/sync_baseline_to_fengchao.sh
#
# 若目标分支已在其它 git worktree 检出（例如 InforCenterRAG-fengchao），
# 会自动到该 worktree 目录执行 merge/push，避免
#   "branch is already checked out at ..."
#
# 环境变量：
#   BASELINE_BRANCH / TARGET_BRANCH / SYNC_COMMIT_MSG / REMOTE
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
# scripts/ 在 drawing-intelligence/ 下；git 根可能是 InforCenterRAG
DI_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
GIT_ROOT="$(git -C "${DI_ROOT}" rev-parse --show-toplevel 2>/dev/null || true)"
if [[ -z "${GIT_ROOT}" ]]; then
  echo "[sync] 错误：未找到 git 仓库（请在 InforCenterRAG / drawing-intelligence 下执行）" >&2
  exit 1
fi
cd "${GIT_ROOT}"

REMOTE="${REMOTE:-origin}"
BASELINE_BRANCH="${BASELINE_BRANCH:-2026/dev/RAG-9.7}"
# 远端分支名使用中文全角括号（），与 TFS/Azure DevOps 上一致
TARGET_BRANCH="${TARGET_BRANCH:-2026/dev/RAG-9.7（蜂巢审图试用）}"
SYNC_COMMIT_MSG="${SYNC_COMMIT_MSG:-分支同步-baseline功能同步更新到蜂巢分支}"

DRY_RUN=0
NO_PUSH=0
ALLOW_DIRTY=0

usage() {
  cat <<'EOF'
用法: sync_baseline_to_fengchao.sh [选项]

将 baseline 合并进蜂巢专项分支（默认再 push）。
若蜂巢分支已在其它 worktree 检出，自动在该 worktree 内合并。

选项:
  --dry-run       只 fetch + 打印将要合并的提交，不改分支、不 push
  --no-push       合并并 commit，但不 push
  --allow-dirty   允许工作区有未提交改动（默认要求干净；检查合并所在目录）
  -h, --help      显示帮助

环境变量:
  BASELINE_BRANCH   默认 2026/dev/RAG-9.7
  TARGET_BRANCH     默认 2026/dev/RAG-9.7（蜂巢审图试用）
  SYNC_COMMIT_MSG   合并提交说明
  REMOTE            默认 origin
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --no-push) NO_PUSH=1; shift ;;
    --allow-dirty) ALLOW_DIRTY=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *)
      echo "[sync] 未知参数: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

# 若某分支已在其它 worktree 检出，返回该 worktree 绝对路径；否则空
_worktree_path_for_branch() {
  local want="$1"
  local path="" branch=""
  while IFS= read -r line; do
    case "${line}" in
      worktree\ *)
        path="${line#worktree }"
        ;;
      branch\ *)
        branch="${line#branch refs/heads/}"
        if [[ "${branch}" == "${want}" ]]; then
          printf '%s\n' "${path}"
          return 0
        fi
        path=""
        branch=""
        ;;
      "")
        path=""
        branch=""
        ;;
    esac
  done < <(git worktree list --porcelain)
  return 1
}

echo "[sync] git 根: ${GIT_ROOT}"
echo "[sync] remote=${REMOTE}"
echo "[sync] baseline=${BASELINE_BRANCH}"
echo "[sync] target=${TARGET_BRANCH}"

PREV_BRANCH="$(git rev-parse --abbrev-ref HEAD)"
echo "[sync] 当前分支: ${PREV_BRANCH}"

# 是否在「本 worktree」里切换了分支（外置 worktree 合并时不切回）
SWITCHED_IN_PLACE=0
TARGET_WT=""
if TARGET_WT="$(_worktree_path_for_branch "${TARGET_BRANCH}")"; then
  :
else
  TARGET_WT=""
fi

cleanup_restore() {
  local ec=$?
  if [[ "${SWITCHED_IN_PLACE}" -eq 1 ]]; then
    if [[ -n "${PREV_BRANCH:-}" ]] && git -C "${GIT_ROOT}" rev-parse --verify "${PREV_BRANCH}" >/dev/null 2>&1; then
      if [[ "$(git -C "${GIT_ROOT}" rev-parse --abbrev-ref HEAD)" != "${PREV_BRANCH}" ]]; then
        echo "[sync] 恢复原分支: ${PREV_BRANCH}"
        git -C "${GIT_ROOT}" checkout "${PREV_BRANCH}" >/dev/null 2>&1 || true
      fi
    fi
  fi
  exit "${ec}"
}
trap cleanup_restore EXIT

echo "[sync] fetch ${REMOTE} …"
git fetch "${REMOTE}" "${BASELINE_BRANCH}" "${TARGET_BRANCH}"

if ! git rev-parse --verify "${REMOTE}/${BASELINE_BRANCH}" >/dev/null 2>&1; then
  echo "[sync] 错误：找不到 ${REMOTE}/${BASELINE_BRANCH}" >&2
  exit 1
fi
if ! git rev-parse --verify "${REMOTE}/${TARGET_BRANCH}" >/dev/null 2>&1; then
  echo "[sync] 错误：找不到 ${REMOTE}/${TARGET_BRANCH}" >&2
  echo "[sync] 提示：远端全名一般为「2026/dev/RAG-9.7（蜂巢审图试用）」（全角括号）" >&2
  exit 1
fi

BASE_SHA="$(git rev-parse "${REMOTE}/${BASELINE_BRANCH}")"
TARGET_SHA="$(git rev-parse "${REMOTE}/${TARGET_BRANCH}")"
echo "[sync] baseline HEAD: ${BASE_SHA:0:10}"
echo "[sync] target   HEAD: ${TARGET_SHA:0:10}"

if git merge-base --is-ancestor "${BASE_SHA}" "${TARGET_SHA}"; then
  echo "[sync] 蜂巢分支已包含 baseline 最新提交，无需合并。"
  exit 0
fi

echo "[sync] baseline 相对蜂巢多出的提交："
git log --oneline "${TARGET_SHA}..${BASE_SHA}" | head -40
AHEAD_COUNT="$(git rev-list --count "${TARGET_SHA}..${BASE_SHA}")"
echo "[sync] 共 ${AHEAD_COUNT} 个提交待并入"

if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo "[sync] dry-run：到此结束（未改本地分支、未 push）"
  if [[ -n "${TARGET_WT}" && "${TARGET_WT}" != "${GIT_ROOT}" ]]; then
    echo "[sync] 提示：正式同步将在 worktree 执行: ${TARGET_WT}"
  fi
  exit 0
fi

# 合并工作目录：优先已检出目标分支的 worktree
MERGE_ROOT="${GIT_ROOT}"
if [[ -n "${TARGET_WT}" ]]; then
  MERGE_ROOT="${TARGET_WT}"
  echo "[sync] 目标分支已在 worktree 检出: ${MERGE_ROOT}"
  echo "[sync] 将在该目录 merge（不在当前目录 checkout 蜂巢分支）"
else
  echo "[sync] checkout 蜂巢分支并跟踪远端 …"
  SWITCHED_IN_PLACE=1
  if git show-ref --verify --quiet "refs/heads/${TARGET_BRANCH}"; then
    git checkout "${TARGET_BRANCH}"
  else
    git checkout -B "${TARGET_BRANCH}" "${REMOTE}/${TARGET_BRANCH}"
  fi
fi

cd "${MERGE_ROOT}"

if [[ "${ALLOW_DIRTY}" -ne 1 ]]; then
  if [[ -n "$(git status --porcelain)" ]]; then
    echo "[sync] 错误：合并目录工作区不干净，请先提交/暂存，或加 --allow-dirty" >&2
    echo "[sync] 目录: ${MERGE_ROOT}" >&2
    git status -sb >&2
    exit 1
  fi
fi

# 与远端蜂巢对齐后再合并 baseline（丢弃该分支上未推送的本地偏离）
echo "[sync] reset --hard ${REMOTE}/${TARGET_BRANCH} @ ${MERGE_ROOT}"
git reset --hard "${REMOTE}/${TARGET_BRANCH}"

echo "[sync] merge ${REMOTE}/${BASELINE_BRANCH} …"
set +e
git merge --no-ff "${REMOTE}/${BASELINE_BRANCH}" -m "${SYNC_COMMIT_MSG}"
MERGE_EC=$?
set -e

if [[ "${MERGE_EC}" -ne 0 ]]; then
  echo "[sync] 合并出现冲突，请在目录 ${MERGE_ROOT} 手动解决后执行：" >&2
  echo "  cd '${MERGE_ROOT}'" >&2
  echo "  git add -A && git commit -m '${SYNC_COMMIT_MSG}'" >&2
  echo "  git push ${REMOTE} HEAD:'${TARGET_BRANCH}'" >&2
  if [[ "${SWITCHED_IN_PLACE}" -eq 1 ]]; then
    echo "  git -C '${GIT_ROOT}' checkout '${PREV_BRANCH}'" >&2
  fi
  # 冲突时不要自动切回
  trap - EXIT
  exit "${MERGE_EC}"
fi

echo "[sync] 合并成功: $(git log -1 --oneline)"

if [[ "${NO_PUSH}" -eq 1 ]]; then
  echo "[sync] --no-push：跳过推送。需要时执行："
  echo "  git -C '${MERGE_ROOT}' push ${REMOTE} HEAD:'${TARGET_BRANCH}'"
  exit 0
fi

echo "[sync] push → ${REMOTE}/${TARGET_BRANCH} …"
git push "${REMOTE}" "HEAD:${TARGET_BRANCH}"
echo "[sync] 完成。"
