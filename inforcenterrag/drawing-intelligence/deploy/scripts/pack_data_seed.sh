#!/usr/bin/env bash
# 打「干净业务 data 种子」：出厂规则 + 空 jobs，不含 _local / 历史任务。
#
# 用法：
#   cd deploy
#   bash scripts/pack_data_seed.sh                         # 默认 PROFILE=factory（九包）
#   DATA_PROFILE=fengchao bash scripts/pack_data_seed.sh   # 九包 + profiles/fengchao 叠加
#   OUT=/tmp/data-seed-factory.tar.gz bash scripts/pack_data_seed.sh
#
# 与 sync_baseline_to_fengchao：共享九包随 git merge；差异放 profiles/<名>/，出库按分支打不同种子。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=_paths.sh
source "${SCRIPT_DIR}/_paths.sh"

DATA_PROFILE="${DATA_PROFILE:-factory}"
RULES_SRC="${PRODUCT_ROOT}/pipeline_all/drawing_review_service/data/rules"
PROFILE_DIR="${RULES_SRC}/profiles/${DATA_PROFILE}"
OUT="${OUT:-/tmp/drawing-migrate-data-${DATA_PROFILE}.tar.gz}"
STAGE="$(mktemp -d /tmp/drawing-data-seed.XXXXXX)"
trap 'rm -rf "${STAGE}"' EXIT

echo "==> pack_data_seed PROFILE=${DATA_PROFILE}"
echo "    rules_src=${RULES_SRC}"
echo "    out=${OUT}"

SEED_DATA="${STAGE}/drawing_review_service/data"
mkdir -p "${SEED_DATA}/rules" "${SEED_DATA}/jobs" "${SEED_DATA}/logs" \
  "${SEED_DATA}/template_config/templates" "${SEED_DATA}/style_config" \
  "${SEED_DATA}/standards" "${SEED_DATA}/text_extract/tasks"

# --- 1) 出厂白名单（与 rules/.gitignore 一致：根目录跟踪文件）---
if [[ ! -f "${RULES_SRC}/_packages.json" ]]; then
  echo "错误：缺少 ${RULES_SRC}/_packages.json" >&2
  exit 1
fi
cp -a "${RULES_SRC}/_packages.json" "${SEED_DATA}/rules/"
[[ -f "${RULES_SRC}/_rule_order.json" ]] && cp -a "${RULES_SRC}/_rule_order.json" "${SEED_DATA}/rules/"
[[ -f "${RULES_SRC}/.gitignore" ]] && cp -a "${RULES_SRC}/.gitignore" "${SEED_DATA}/rules/"
[[ -f "${RULES_SRC}/README.md" ]] && cp -a "${RULES_SRC}/README.md" "${SEED_DATA}/rules/"

# 仅复制根下已跟踪风格的规则 JSON（跳过 _local、profiles）
find "${RULES_SRC}" -maxdepth 1 -type f -name '*.json' ! -name '_*' -print0 \
  | while IFS= read -r -d '' f; do
      cp -a "$f" "${SEED_DATA}/rules/"
    done

if [[ -d "${RULES_SRC}/_examples" ]]; then
  mkdir -p "${SEED_DATA}/rules/_examples"
  # 只带出厂 examples（若过大可后续再裁）
  cp -a "${RULES_SRC}/_examples/." "${SEED_DATA}/rules/_examples/" 2>/dev/null || true
fi

# --- 2) profile 叠加（蜂巢等）；约定放在 profiles/<名>/，可含 _packages 片段与额外 json ---
if [[ "${DATA_PROFILE}" != "factory" ]]; then
  if [[ ! -d "${PROFILE_DIR}" ]]; then
    echo "警告: 无 ${PROFILE_DIR}，仅打出厂九包。请在蜂巢分支维护 profiles/fengchao/" >&2
  else
    echo "==> 合并 profile ${DATA_PROFILE} ← ${PROFILE_DIR}"
    # 额外规则文件
    find "${PROFILE_DIR}" -maxdepth 1 -type f -name '*.json' ! -name '_packages*.json' -print0 \
      | while IFS= read -r -d '' f; do
          cp -a "$f" "${SEED_DATA}/rules/"
        done
    if [[ -d "${PROFILE_DIR}/_examples" ]]; then
      mkdir -p "${SEED_DATA}/rules/_examples"
      cp -a "${PROFILE_DIR}/_examples/." "${SEED_DATA}/rules/_examples/" 2>/dev/null || true
    fi
    # 可选：_packages.overlay.json 与出厂合并 name 列表
    if [[ -f "${PROFILE_DIR}/_packages.overlay.json" ]]; then
      python3 - <<PY
import json
from pathlib import Path
base = Path("${SEED_DATA}/rules/_packages.json")
ov = Path("${PROFILE_DIR}/_packages.overlay.json")
b = json.loads(base.read_text(encoding="utf-8"))
o = json.loads(ov.read_text(encoding="utf-8"))
bp = b.get("packages") if isinstance(b, dict) else b
op = o.get("packages") if isinstance(o, dict) else o
if not isinstance(bp, list):
    bp = []
if not isinstance(op, list):
    op = []
seen = { (p.get("id") if isinstance(p, dict) else p) for p in bp }
for p in op:
    key = p.get("id") if isinstance(p, dict) else p
    if key not in seen:
        bp.append(p)
        seen.add(key)
out = {"packages": bp} if isinstance(b, dict) else bp
if isinstance(b, dict):
    b = dict(b)
    b["packages"] = bp
    base.write_text(json.dumps(b, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
else:
    base.write_text(json.dumps(bp, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print("merged packages:", len(bp))
PY
    fi
  fi
fi

# 明确不带 _local
rm -rf "${SEED_DATA}/rules/_local"

# 出厂模板/样式种子（若有 builtin）
TC="${PRODUCT_ROOT}/pipeline_all/drawing_review_service/data/template_config"
SC="${PRODUCT_ROOT}/pipeline_all/drawing_review_service/data/style_config"
[[ -f "${TC}/fields.builtin.json" ]] && cp -a "${TC}/fields.builtin.json" "${SEED_DATA}/template_config/" || true
[[ -f "${SC}/config.builtin.json" ]] && cp -a "${SC}/config.builtin.json" "${SEED_DATA}/style_config/" || true
touch "${SEED_DATA}/template_config/templates/.gitkeep"

pkg_count="$(python3 -c "import json; d=json.load(open('${SEED_DATA}/rules/_packages.json')); print(len(d.get('packages',d) if isinstance(d,dict) else d))")"
echo "==> 种子规则包数量: ${pkg_count}"

mkdir -p "$(dirname "${OUT}")"
tar -czf "${OUT}" -C "${STAGE}" drawing_review_service
echo "==> 完成 ${OUT} ($(du -h "${OUT}" | awk '{print $1}'))"
echo "    种子顶层目录: drawing_review_service/"
echo "    现场解压: tar -xzf <data.tar.gz> -C <产品根>/pipeline_all"
echo "    正确路径: …/pipeline_all/drawing_review_service/data/"
echo "    错误示例: -C 指到 drawing_review_service 会导致多一层 drawing_review_service/"
