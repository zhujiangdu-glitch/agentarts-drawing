"""orientation-service 配置加载。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

try:
    import yaml
except ImportError as e:
    raise ImportError("请安装 PyYAML: pip install pyyaml") from e

_SERVICE_ROOT = Path(__file__).resolve().parents[1]
_PIPELINE_ALL = _SERVICE_ROOT.parent
_DEFAULT_CONFIG = _SERVICE_ROOT / "config" / "default.yaml"
_CENTRAL_CONFIG = _PIPELINE_ALL / "config" / "orientation-service.yaml"


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for k, v in override.items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _load_yaml_with_includes(path: Path, stack: Optional[set] = None) -> Dict[str, Any]:
    stack = stack or set()
    path = path.expanduser().resolve()
    if path in stack:
        raise ValueError(f"循环 _include: {path}")
    stack.add(path)
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    includes = raw.pop("_include", None) or []
    if isinstance(includes, str):
        includes = [includes]
    merged: Dict[str, Any] = {}
    base_dir = path.parent
    for inc in includes:
        inc_path = Path(str(inc))
        if not inc_path.is_absolute():
            inc_path = (base_dir / inc_path).resolve()
        if inc_path.is_file():
            merged = _deep_merge(merged, _load_yaml_with_includes(inc_path, stack=stack))
    return _deep_merge(merged, raw)


def _resolve_config_path(path: str | Path | None) -> Path:
    if path:
        return Path(path).expanduser().resolve()
    for env_key in ("ORIENTATION_CONFIG", "PIPELINE_CONFIG"):
        raw = os.environ.get(env_key, "").strip()
        if raw:
            return Path(raw).expanduser().resolve()
    if _CENTRAL_CONFIG.is_file():
        return _CENTRAL_CONFIG.resolve()
    return _DEFAULT_CONFIG.resolve()


@dataclass
class OrientationServiceConfig:
    config_path: Path
    host: str
    port: int
    public_base_url: str
    base_dir: Path
    layout_base_url: str
    layout_mode: str
    layout_conf: float
    layout_timeout_sec: int
    vote_top_k: int
    vote_classes: tuple[str, ...]
    layout_box_pad: int
    paddle_device: Optional[str]
    paddle_model_name: str
    paddle_inference: str
    upright_filename: str
    raw: Dict[str, Any]


def load_config(path: str | Path | None = None) -> OrientationServiceConfig:
    cfg_path = _resolve_config_path(path)
    data = _load_yaml_with_includes(cfg_path)
    srv = data.get("server") or {}
    layout = data.get("layout_service") or {}
    vote = data.get("vote") or {}
    paddle = data.get("paddle") or {}
    output = data.get("output") or {}
    storage = data.get("storage") or {}

    from orientation_service.utils.workdir import resolve_base_dir

    from pipeline_shared.ai_model_client import load_ai_model_service_url

    # env / shared 优先于 docker yaml 误写的 dimension:8068
    layout_base = (
        os.environ.get("AI_MODEL_SERVICE_URL")
        or os.environ.get("LAYOUT_API_BASE_URL")
        or data.get("AI_MODEL_SERVICE_URL")
        or load_ai_model_service_url(data)
        or layout.get("base_url")
    )
    layout_mode = str(layout.get("mode") or "upload").strip().lower()
    if layout_mode not in ("path", "upload"):
        layout_mode = "upload"

    public_base = str(
        os.environ.get("ORIENTATION_PUBLIC_BASE_URL") or srv.get("public_base_url") or ""
    ).rstrip("/")
    if not public_base:
        host = str(os.environ.get("ORIENTATION_SERVICE_HOST") or srv.get("host") or "0.0.0.0")
        port = int(os.environ.get("ORIENTATION_SERVICE_PORT") or srv.get("port") or 8069)
        if host in ("0.0.0.0", "::", ""):
            public_base = f"http://127.0.0.1:{port}"
        else:
            public_base = f"http://{host}:{port}"

    base_dir = resolve_base_dir(str(storage.get("base_dir") or "data"), service_root=_SERVICE_ROOT)
    classes_raw = vote.get("classes") or ("table", "note")
    classes = tuple(str(c).strip().lower() for c in classes_raw if str(c).strip())

    return OrientationServiceConfig(
        config_path=cfg_path,
        host=str(os.environ.get("ORIENTATION_SERVICE_HOST") or srv.get("host") or "0.0.0.0"),
        port=int(os.environ.get("ORIENTATION_SERVICE_PORT") or srv.get("port") or 8069),
        public_base_url=public_base,
        base_dir=base_dir,
        layout_base_url=str(layout_base).rstrip("/"),
        layout_mode=layout_mode,
        layout_conf=float(layout.get("conf") or 0.5),
        layout_timeout_sec=int(layout.get("timeout_sec") or 180),
        vote_top_k=max(1, int(vote.get("top_k") or 5)),
        vote_classes=classes or ("table", "note"),
        layout_box_pad=max(0, int(vote.get("box_pad") or 8)),
        paddle_device=str(paddle.get("device") or "").strip() or None,
        paddle_model_name=str(paddle.get("model_name") or "PP-LCNet_x1_0_doc_ori"),
        paddle_inference=str(paddle.get("inference") or "http").strip().lower(),
        upright_filename=str(output.get("upright_filename") or "page_upright.png"),
        raw=data,
    )
