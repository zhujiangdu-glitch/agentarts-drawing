#!/usr/bin/env bash
# 将规则 JSON 中 few-shot img_path 规范为相对 rules_dir 的 _examples/... 路径
# 用法: ./scripts/migrate_rule_example_paths.sh [rules_dir]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PA="$ROOT/pipeline_all"
export PYTHONPATH="${PA}:${PYTHONPATH:-}"
RULES_DIR="${1:-$PA/drawing_review_service/data/rules}"
python3 -c "
from pathlib import Path
from drawing_review_service.path_compat import migrate_rule_example_paths
rules_dir = Path(r'''${RULES_DIR}''')
stats = migrate_rule_example_paths(rules_dir)
print(f'[migrate] rules_dir={rules_dir}')
print(
    f\"[migrate] scanned={stats['scanned']} \"
    f\"updated_rules={stats['updated_rules']} updated_paths={stats['updated_paths']}\"
)
"
