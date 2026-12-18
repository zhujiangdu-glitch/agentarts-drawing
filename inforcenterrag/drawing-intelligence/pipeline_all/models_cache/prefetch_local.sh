#!/usr/bin/env bash
# 在 215 本机预热 Paddle 官方模型到 pipeline_all/models_cache（服务默认已指向此目录）
set -euo pipefail

CACHE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PIPELINE_ALL="$(cd "${CACHE_DIR}/.." && pwd)"
export PYTHONPATH="${PIPELINE_ALL}${PYTHONPATH:+:}${PYTHONPATH:-}"

python - <<'PY'
from models_cache.bootstrap import apply_models_cache, status
import json
apply_models_cache()
print(json.dumps(status(), ensure_ascii=False, indent=2))
PY

echo "==> [1/2] LayoutDetection PP-DocLayout-L"
python - <<'PY'
from models_cache.bootstrap import apply_models_cache
apply_models_cache()
from paddleocr import LayoutDetection
LayoutDetection(model_name="PP-DocLayout-L")
print("PP-DocLayout-L OK")
PY

echo "==> [2/2] PaddleOCR PP-OCRv5 mobile"
python - <<'PY'
import os
from models_cache.bootstrap import apply_models_cache
apply_models_cache()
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

echo "==> 完成。官方模型目录："
ls -la "${CACHE_DIR}/paddlex/official_models" 2>/dev/null || true
echo "打包: bash drawing-intelligence/deploy/scripts/pack_models_cache.sh"
