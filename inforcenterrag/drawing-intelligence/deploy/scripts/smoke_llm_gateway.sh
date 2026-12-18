#!/usr/bin/env bash
# =============================================================================
# smoke_llm_gateway.sh —— 测试大模型 OpenAI 兼容通路（chat/completions）
#
# 【仅本脚本】地址 / 密钥 / 模型写死在下方，方便现场直接跑。
# 用法：bash deploy/scripts/smoke_llm_gateway.sh
# 可选：PROMPT='你好' TIMEOUT_SEC=60 VERBOSE=1 bash deploy/scripts/smoke_llm_gateway.sh
# =============================================================================
set -euo pipefail

# ---------- 写死配置（仅本文件）----------
BASE_URL="https://llmproxy.gwm.cn/v1"
TOKEN="Wd8S929dE5s2/3DQWXrvdYqf1MFJn8IcGqaTP8WjBRqwyOhPlvxOSlG8NZJ4YiH4nB5TCCfT9ktZ"
MODEL="qwen35-122b-a10b"
# ---------------------------------------

PROMPT="${PROMPT:-请用一句话介绍你自己。}"
TIMEOUT_SEC="${TIMEOUT_SEC:-60}"
VERBOSE="${VERBOSE:-0}"

BASE_URL="${BASE_URL%/}"
if [[ "${BASE_URL}" == */chat/completions ]]; then
  BASE_URL="${BASE_URL%/chat/completions}"
fi

URL="${BASE_URL}/chat/completions"
BODY="$(PROMPT="${PROMPT}" MODEL="${MODEL}" python3 - <<'PY'
import json, os
print(json.dumps({
    "model": os.environ["MODEL"],
    "messages": [{"role": "user", "content": os.environ["PROMPT"]}],
    "temperature": 0.2,
    "max_tokens": 256,
    "stream": False,
}, ensure_ascii=False))
PY
)"

echo "==> LLM smoke"
echo "    url=${URL}"
echo "    model=${MODEL}"
echo "    token_len=${#TOKEN}"

TMP="$(mktemp)"
trap 'rm -f "${TMP}"' EXIT

HTTP_CODE="$(
  curl -sS -o "${TMP}" -w '%{http_code}' \
    --connect-timeout 15 \
    --max-time "${TIMEOUT_SEC}" \
    -X POST "${URL}" \
    -H "Content-Type: application/json" \
    -H "Authorization: Bearer ${TOKEN}" \
    -H "api-key: ${TOKEN}" \
    -d "${BODY}"
)"

echo "    http_status=${HTTP_CODE}"

if [[ "${VERBOSE}" == "1" ]]; then
  echo "---- raw response ----"
  cat "${TMP}"
  echo
  echo "----------------------"
fi

if [[ "${HTTP_CODE}" != "200" && "${HTTP_CODE}" != "201" ]]; then
  echo "失败: HTTP ${HTTP_CODE}" >&2
  head -c 2000 "${TMP}" >&2 || true
  echo >&2
  exit 1
fi

python3 - "${TMP}" <<'PY'
import json, sys
path = sys.argv[1]
raw = open(path, "r", encoding="utf-8").read()
try:
    data = json.loads(raw)
except Exception as e:
    print("失败: 响应不是 JSON:", e)
    print(raw[:800])
    sys.exit(1)

content = None
if isinstance(data, dict):
    choices = data.get("choices") or []
    if choices:
        msg = (choices[0] or {}).get("message") or {}
        content = msg.get("content")
        if content is None:
            content = (choices[0] or {}).get("text")
    if content is None:
        content = data.get("output") or data.get("result") or data.get("data")

if not content:
    print("失败: 200 但未解析到 assistant 文本")
    print(raw[:1200])
    sys.exit(1)

text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
print("==== 模型回复 ====")
print(text.strip()[:2000])
print("==== OK：大模型通路可用 ====")
PY
