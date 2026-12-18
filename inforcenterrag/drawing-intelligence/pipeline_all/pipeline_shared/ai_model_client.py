"""调用配置中的 AI 模型服务。

应用仓禁止 import ai_model_service；只走 HTTP。
默认 multipart 上传；429 可重试。
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

import requests
import yaml

from pipeline_shared.model_log import log_model_error, log_model_http_error

logger = logging.getLogger(__name__)

_DEFAULT_URL = "http://127.0.0.1:8100"
_IMAGE_SUFFIX = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}


class AiModelClientError(RuntimeError):
    pass


def _url_from_mapping(data: Mapping[str, Any] | None) -> str:
    if not data:
        return ""
    top = str(data.get("AI_MODEL_SERVICE_URL") or "").strip()
    if top:
        return top.rstrip("/")
    block = data.get("ai_model_service") or {}
    if isinstance(block, dict):
        return str(block.get("base_url") or block.get("url") or "").strip().rstrip("/")
    return ""


def load_ai_model_service_url(cfg: Mapping[str, Any] | None = None) -> str:
    """环境变量 AI_MODEL_SERVICE_URL > yaml / shared；默认本机 :8100。"""
    import os

    env = (os.environ.get("AI_MODEL_SERVICE_URL") or "").strip().rstrip("/")
    if env:
        return env
    found = _url_from_mapping(cfg)
    if found:
        return found
    try:
        from pipeline_shared.redis_config import load_shared_config

        found = _url_from_mapping(load_shared_config())
        if found:
            return found
    except Exception:
        pass
    shared = Path(__file__).resolve().parents[1] / "config" / "shared.yaml"
    if shared.is_file():
        try:
            data = yaml.safe_load(shared.read_text(encoding="utf-8")) or {}
            found = _url_from_mapping(data if isinstance(data, dict) else {})
            if found:
                return found
        except Exception:
            pass
    return _DEFAULT_URL


def timeout_sec(cfg: Mapping[str, Any] | None = None, default: int = 180) -> int:
    if cfg:
        block = cfg.get("ai_model_service") if isinstance(cfg.get("ai_model_service"), dict) else {}
        if block and block.get("timeout_sec") is not None:
            return int(block["timeout_sec"])
    return int(default)


def default_layout_api(cfg: Mapping[str, Any] | None = None) -> Dict[str, Any]:
    """业务仓版面 HTTP 调用参数（算力仓 multipart）。"""
    return {
        "base_url": load_ai_model_service_url(cfg),
        "mode": "upload",
        "timeout_sec": timeout_sec(cfg),
        "conf": None,
    }


def retry_429(cfg: Mapping[str, Any] | None = None, default: int = 3) -> int:
    if cfg:
        block = cfg.get("ai_model_service") if isinstance(cfg.get("ai_model_service"), dict) else {}
        if block and block.get("retry_429") is not None:
            return max(0, int(block["retry_429"]))
    return max(0, int(default))


def _raise_http(resp: requests.Response, what: str, *, model: str = "") -> None:
    log_model_http_error(logger, resp, kind=what, model=model)
    detail = resp.text[:500]
    try:
        payload = resp.json()
        if isinstance(payload, dict):
            detail = str(payload.get("detail") or detail)
    except Exception:
        pass
    raise AiModelClientError(f"{what} HTTP {resp.status_code}: {detail}")


def _compute_auth_headers() -> Dict[str, str]:
    """版面、符号、OCR 每次都带密钥。direct 使用 Bearer，proxy 按请求头名称发送原值。"""
    import os

    from pipeline_shared.openai_provider import authorization_headers

    return authorization_headers(
        os.environ.get("COMPUTE_API_KEY") or "",
        os.environ.get("COMPUTE_ACCESS") or "direct",
        os.environ.get("COMPUTE_API_KEY_HEADER") or "Authorization",
    )


def _with_model_field(fields: Optional[Dict[str, str]], model_env: str) -> Dict[str, str]:
    """代理按请求里的 model 选择平台上登记的模型。直连时不传这个字段。"""
    import os

    merged = dict(fields or {})
    if (os.environ.get("COMPUTE_ACCESS") or "").strip().lower() != "proxy":
        return merged
    model = (os.environ.get(model_env) or "").strip()
    if model:
        merged["model"] = model
    return merged


def _post_multipart(
    url: str,
    image_path: str | Path,
    *,
    fields: Optional[Dict[str, str]] = None,
    timeout: int = 180,
    retries: int = 3,
    what: str = "ai-model-service",
) -> Dict[str, Any]:
    path = Path(image_path).expanduser().resolve()
    if not path.is_file():
        raise AiModelClientError(f"图像不存在: {path}")
    if path.suffix.lower() not in _IMAGE_SUFFIX:
        raise AiModelClientError(f"不支持的文件类型: {path.suffix}")
    last_exc: Optional[Exception] = None
    attempts = max(1, retries + 1)
    for i in range(attempts):
        try:
            with path.open("rb") as fh:
                resp = requests.post(
                    url,
                    files={"file": (path.name, fh, "application/octet-stream")},
                    data=fields or None,
                    headers=_compute_auth_headers() or None,
                    timeout=timeout,
                )
        except requests.RequestException as exc:
            last_exc = AiModelClientError(f"{what} 不可达: {exc}")
            log_model_error(logger, kind=what, url=url, model=str((fields or {}).get("model") or ""), detail=str(exc))
            time.sleep(min(2 * (i + 1), 8))
            continue
        model_name = str((fields or {}).get("model") or "")
        if resp.status_code == 429 and i + 1 < attempts:
            log_model_http_error(logger, resp, kind=what, model=model_name)
            time.sleep(min(2 * (i + 1), 8))
            continue
        if resp.status_code >= 400:
            _raise_http(resp, what, model=model_name)
        try:
            data = resp.json()
        except ValueError as exc:
            log_model_error(
                logger,
                kind=what,
                url=url,
                model=model_name,
                status=resp.status_code,
                detail=f"响应不是 JSON: {exc}",
            )
            raise AiModelClientError(f"{what} 响应格式无效") from exc
        if not isinstance(data, dict):
            log_model_error(
                logger,
                kind=what,
                url=url,
                model=model_name,
                status=resp.status_code,
                detail="响应不是 JSON 对象",
            )
            raise AiModelClientError(f"{what} 响应格式无效")
        return data
    raise last_exc or AiModelClientError(f"{what} 请求失败")


def detections_from_response(data: Mapping[str, Any]) -> List[Dict[str, Any]]:
    items = data.get("detections") or []
    out: List[Dict[str, Any]] = []
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        bbox = item.get("bbox") or item.get("xyxy") or []
        if len(bbox) < 4:
            continue
        label = str(item.get("label") or item.get("class_name") or "")
        out.append(
            {
                "class_id": int(item.get("class_id", idx)),
                "class_name": label,
                "confidence": float(item.get("confidence") or item.get("score") or 0.0),
                "xyxy": [float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])],
                "label": label,
                "bbox": [float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])],
            }
        )
    return out


def _service_url(env_name: str, base_url: Optional[str], path: str) -> str:
    """优先使用完整接口地址；未配置时才用服务根地址拼接路径。"""
    import os

    explicit = (os.environ.get(env_name) or "").strip().rstrip("/")
    if explicit:
        return explicit
    base = (base_url or load_ai_model_service_url()).rstrip("/")
    return f"{base}{path}"


def drawing_layout_detect(
    image_path: str | Path,
    *,
    base_url: Optional[str] = None,
    conf: Optional[float] = None,
    timeout: int = 180,
) -> Dict[str, Any]:
    fields = {}
    if conf is not None:
        fields["conf"] = str(conf)
    return _post_multipart(
        _service_url("DRAWING_LAYOUT_URL", base_url, "/v1/drawing/layout/detect"),
        image_path,
        fields=_with_model_field(fields, "DRAWING_LAYOUT_MODEL"),
        timeout=timeout,
        what="drawing/layout",
    )


def drawing_symbol_detect(
    image_path: str | Path,
    *,
    base_url: Optional[str] = None,
    conf: Optional[float] = None,
    timeout: int = 180,
) -> Dict[str, Any]:
    fields = {}
    if conf is not None:
        fields["conf"] = str(conf)
    return _post_multipart(
        _service_url("DRAWING_SYMBOL_URL", base_url, "/v1/drawing/symbol/detect"),
        image_path,
        fields=_with_model_field(fields, "DRAWING_SYMBOL_MODEL"),
        timeout=timeout,
        what="drawing/symbol",
    )


def ocr_text_recognize(
    image_path: str | Path,
    *,
    base_url: Optional[str] = None,
    timeout: int = 180,
) -> List[Dict[str, Any]]:
    data = _post_multipart(
        _service_url("DRAWING_OCR_TEXT_URL", base_url, "/v1/drawing/ocr/text/recognize"),
        image_path,
        fields=_with_model_field(None, "DRAWING_OCR_TEXT_MODEL"),
        timeout=timeout,
        what="ocr/text",
    )
    return list(data.get("items") or [])


def ocr_dimension_recognize(
    image_path: str | Path,
    *,
    base_url: Optional[str] = None,
    timeout: int = 180,
) -> List[Dict[str, Any]]:
    data = _post_multipart(
        _service_url("DRAWING_OCR_DIMENSION_URL", base_url, "/v1/drawing/ocr/dimension/recognize"),
        image_path,
        fields=_with_model_field(None, "DRAWING_OCR_DIMENSION_MODEL"),
        timeout=timeout,
        what="ocr/dimension",
    )
    return list(data.get("items") or [])


def orientation_classify(
    image_path: str | Path,
    *,
    base_url: Optional[str] = None,
    timeout: int = 180,
) -> Dict[str, Any]:
    base = (base_url or load_ai_model_service_url()).rstrip("/")
    return _post_multipart(
        f"{base}/v1/drawing/orientation/classify",
        image_path,
        timeout=timeout,
        what="orientation",
    )


def orientation_classify_array(
    image: Any,
    *,
    base_url: Optional[str] = None,
    timeout: int = 180,
) -> Dict[str, Any]:
    """对 ndarray / PIL 图做方向分类（投票切片用）。"""
    if isinstance(image, (str, Path)):
        return orientation_classify(image, base_url=base_url, timeout=timeout)
    import os
    import tempfile

    from PIL import Image
    import numpy as np

    arr = np.asarray(image)
    fd, name = tempfile.mkstemp(suffix=".png", prefix="ori_")
    tmp = Path(name)
    try:
        Image.fromarray(arr).save(tmp)
    finally:
        os.close(fd)
    try:
        return orientation_classify(tmp, base_url=base_url, timeout=timeout)
    finally:
        tmp.unlink(missing_ok=True)


def doc_layout_detect(
    image_path: str | Path,
    *,
    base_url: Optional[str] = None,
    timeout: int = 180,
) -> Dict[str, Any]:
    base = (base_url or load_ai_model_service_url()).rstrip("/")
    return _post_multipart(
        f"{base}/v1/doc/layout/detect",
        image_path,
        timeout=timeout,
        what="doc/layout",
    )


def ocr_items_to_paddle_page(items: List[Mapping[str, Any]]) -> Dict[str, Any]:
    """把算力仓 OCR items 转成现网 Paddle predict 单页字典。"""
    texts, scores, boxes = [], [], []
    for it in items:
        texts.append(str(it.get("text") or ""))
        scores.append(float(it.get("score") or 0.0))
        bbox = it.get("bbox") or []
        if len(bbox) >= 4:
            boxes.append([float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])])
        else:
            boxes.append([0.0, 0.0, 0.0, 0.0])
    return {"rec_texts": texts, "rec_scores": scores, "rec_boxes": boxes}


class RemoteTextOcrEngine:
    """兼容 text-extract ``ocr_engine.predict(path)``。"""

    def __init__(self, *, base_url: Optional[str] = None, timeout: int = 180) -> None:
        self.base_url = (base_url or load_ai_model_service_url()).rstrip("/")
        self.timeout = timeout

    def predict(self, input: Any, **_kwargs: Any) -> List[Dict[str, Any]]:
        path = input
        tmp: Optional[Path] = None
        if not isinstance(input, (str, Path)):
            import tempfile

            from PIL import Image
            import numpy as np

            arr = np.asarray(input)
            if arr.ndim == 3 and arr.shape[2] == 3:
                arr = arr[:, :, ::-1]  # 标题裁剪等路径多为 OpenCV BGR
            fd, name = tempfile.mkstemp(suffix=".png", prefix="ocr_text_")
            tmp = Path(name)
            try:
                Image.fromarray(arr).save(tmp)
            finally:
                import os

                os.close(fd)
            path = tmp
        try:
            items = ocr_text_recognize(path, base_url=self.base_url, timeout=self.timeout)
            return [ocr_items_to_paddle_page(items)]
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
