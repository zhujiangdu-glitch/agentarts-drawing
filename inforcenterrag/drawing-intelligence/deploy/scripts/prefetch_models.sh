#!/usr/bin/env bash
# 在已启动的 Compose 栈中预热 Paddle/PaddleX 模型到挂载的 models_cache。
# 需能访问 ModelScope / 官网；预热后可 pack 离线带走。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=_paths.sh
source "${SCRIPT_DIR}/_paths.sh"
cd "${DEPLOY_DIR}"

COMPOSE=(docker compose -f compose.yml)
if [[ -f compose.gpu.yml ]] && docker compose -f compose.yml -f compose.gpu.yml ps --status running 2>/dev/null | grep -q standard; then
  COMPOSE=(docker compose -f compose.yml -f compose.gpu.yml)
fi

echo "==> Compose: ${COMPOSE[*]}"
echo "==> 确保 models_cache 已挂载到 /root/.paddlex（见 compose.yml）"

mkdir -p "${PIPELINE_ALL}/models_cache/paddlex"

echo "==> [1/2] standard: LayoutDetection PP-DocLayout-L"
"${COMPOSE[@]}" exec -T standard python - <<'PY'
import os
os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
from paddleocr import LayoutDetection
LayoutDetection(model_name="PP-DocLayout-L")
print("PP-DocLayout-L OK")
PY

echo "==> [2/2] text-extract-worker: PaddleOCR PP-OCRv5 mobile"
"${COMPOSE[@]}" exec -T text-extract-worker python - <<'PY'
import os
os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
os.environ.setdefault("INFERENCE_DEVICE", "cpu")
from paddleocr import PaddleOCR
PaddleOCR(
    device=os.environ.get("INFERENCE_DEVICE", "cpu"),
    text_detection_model_name="PP-OCRv5_mobile_det",
    text_recognition_model_name="PP-OCRv5_mobile_rec",
    use_doc_orientation_classify=False,
    use_doc_unwarping=False,
    use_textline_orientation=False,
)
print("PP-OCRv5 mobile OK")
PY

echo "==> 预热完成。请检查宿主机："
echo "    ls -la ${PIPELINE_ALL}/models_cache/paddlex/"
echo "    然后: bash scripts/pack_models_cache.sh"
