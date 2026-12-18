"""自研权重注册表：model_id → 绝对路径。

应用仓已不再持有权重；默认 ``pipeline_all/model_weights/registry.yaml`` 通常不存在。
推理权重在同级 ``ai-model-service/model_weights``。本模块仅供遗留脚本 / 可选元数据解析。
"""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Optional, Union

try:
    import yaml
except ImportError as e:
    raise ImportError("请安装 PyYAML: pip install pyyaml") from e

_PIPELINE_ALL = Path(__file__).resolve().parents[1]
_DEFAULT_REGISTRY = _PIPELINE_ALL / "model_weights" / "registry.yaml"


def pipeline_all_root() -> Path:
    return _PIPELINE_ALL


def default_registry_path() -> Path:
    return _DEFAULT_REGISTRY


@lru_cache(maxsize=4)
def load_registry(registry_path: str = "") -> Dict[str, Any]:
    """加载 registry.yaml；``registry_path`` 空则用默认路径。"""
    path = Path(registry_path).expanduser().resolve() if registry_path else _DEFAULT_REGISTRY
    if not path.is_file():
        raise FileNotFoundError(f"模型注册表不存在: {path}")
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError(f"模型注册表格式错误（期望 mapping）: {path}")
    return data


def clear_registry_cache() -> None:
    load_registry.cache_clear()


def _weights_root(registry: Dict[str, Any], registry_file: Path) -> Path:
    """权重根目录：默认定在 registry.yaml 所在目录。"""
    root = registry.get("root")
    if root:
        p = Path(str(root)).expanduser()
        if not p.is_absolute():
            p = (registry_file.parent / p).resolve()
        return p
    return registry_file.parent.resolve()


def resolve_model_weights(
    model_id: str,
    *,
    version: Optional[str] = None,
    registry_path: Optional[Union[str, Path]] = None,
    verify_sha256: bool = False,
) -> Path:
    """按 model_id（及可选 version）解析权重绝对路径。

    Args:
        model_id: registry 中的模型 ID（如 ``layout_rtdetr``）。
        version: 钉死版本；空则用 ``active``。
        registry_path: 注册表路径；默认 ``model_weights/registry.yaml``。
        verify_sha256: 为 True 时校验文件 sha256（与 registry 声明一致）。

    Returns:
        权重文件绝对路径。

    Raises:
        KeyError / FileNotFoundError / ValueError
    """
    mid = str(model_id or "").strip()
    if not mid:
        raise ValueError("model_id 不能为空")

    reg_file = Path(registry_path).expanduser().resolve() if registry_path else _DEFAULT_REGISTRY
    registry = load_registry(str(reg_file))
    models = registry.get("models") or {}
    if mid not in models:
        raise KeyError(f"registry 中无此 model_id: {mid!r}（已知: {sorted(models)}）")

    entry = models[mid] or {}
    versions = entry.get("versions") or {}
    ver = str(version or entry.get("active") or "").strip()
    if not ver:
        raise ValueError(f"模型 {mid!r} 未设置 active，且未传入 version")
    if ver not in versions:
        raise KeyError(f"模型 {mid!r} 无版本 {ver!r}（已知: {sorted(versions)}）")

    meta = versions[ver] or {}
    rel = str(meta.get("path") or "").strip()
    if not rel:
        raise ValueError(f"模型 {mid!r} 版本 {ver!r} 缺少 path")

    root = _weights_root(registry, reg_file)
    path = Path(rel).expanduser()
    if not path.is_absolute():
        path = (root / path).resolve()
    else:
        path = path.resolve()

    kind = str(meta.get("kind") or "file").strip().lower()
    if kind == "directory":
        if not path.is_dir():
            raise FileNotFoundError(
                f"权重目录不存在: {path}（model_id={mid!r} version={ver!r}）"
            )
    elif not path.is_file():
        raise FileNotFoundError(
            f"权重文件不存在: {path}（model_id={mid!r} version={ver!r}）"
        )

    expected = str(meta.get("sha256") or "").strip().lower()
    if verify_sha256 and expected:
        hash_path = path
        if kind == "directory":
            hash_path = path / str(meta.get("sha256_file") or "inference.pdiparams")
        if not hash_path.is_file():
            raise FileNotFoundError(
                f"权重校验文件不存在: {hash_path}（model_id={mid!r} version={ver!r}）"
            )
        actual = _sha256_file(hash_path)
        if actual != expected:
            raise ValueError(
                f"权重 sha256 不匹配: {hash_path}\n  expected={expected}\n  actual={actual}"
            )
    return path


def try_resolve_model_weights(
    model_id: str,
    *,
    version: Optional[str] = None,
    registry_path: Optional[Union[str, Path]] = None,
    verify_sha256: bool = False,
) -> Optional[Path]:
    """``resolve_model_weights`` 的宽松版：注册表或文件不在本仓时返回 None。"""
    try:
        return resolve_model_weights(
            model_id,
            version=version,
            registry_path=registry_path,
            verify_sha256=verify_sha256,
        )
    except (FileNotFoundError, KeyError, ValueError):
        return None


def resolve_weights_from_section(
    section: Optional[Dict[str, Any]],
    *,
    default_model_id: str = "",
    weights_key: str = "weights",
    model_id_key: str = "model_id",
    model_version_key: str = "model_version",
    base_dir: Optional[Path] = None,
    pipeline_all: Optional[Path] = None,
    registry_path: Optional[Union[str, Path]] = None,
) -> Path:
    """从配置段解析权重路径。

    优先级：
    1. ``model_id``（+ 可选 ``model_version``）→ registry
    2. 非空 ``weights`` / ``layout_weights`` 路径（绝对，或相对 pipeline_all / base_dir）
    3. ``default_model_id`` → registry
    """
    sec = section or {}
    mid = str(sec.get(model_id_key) or "").strip()
    ver = str(sec.get(model_version_key) or "").strip() or None
    if mid:
        return resolve_model_weights(mid, version=ver, registry_path=registry_path)

    raw_weights = sec.get(weights_key)
    if raw_weights is None and weights_key != "layout_weights":
        raw_weights = sec.get("layout_weights")
    weights_str = str(raw_weights or "").strip()
    if weights_str:
        return _resolve_legacy_path(
            weights_str,
            base_dir=base_dir,
            pipeline_all=pipeline_all or _PIPELINE_ALL,
        )

    if default_model_id:
        return resolve_model_weights(
            default_model_id, version=ver, registry_path=registry_path
        )

    raise ValueError(
        f"配置段未提供 {model_id_key!r} 或有效的 {weights_key!r}，"
        f"且无 default_model_id"
    )


def _resolve_legacy_path(
    p: str,
    *,
    base_dir: Optional[Path],
    pipeline_all: Path,
) -> Path:
    path = Path(p).expanduser()
    if path.is_absolute():
        out = path.resolve()
    else:
        # 优先相对 pipeline_all（models_cache/...、model_weights/...）
        cand = (pipeline_all / path).resolve()
        if cand.is_file():
            out = cand
        elif base_dir is not None:
            out = (base_dir / path).resolve()
        else:
            out = cand
    if not out.is_file() and not out.is_dir():
        raise FileNotFoundError(f"权重路径不存在: {out}（配置路径={p!r}）")
    return out


def _sha256_file(path: Path, *, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def active_version(model_id: str, *, registry_path: Optional[Union[str, Path]] = None) -> str:
    """返回某模型当前 active 版本号。"""
    reg_file = Path(registry_path).expanduser().resolve() if registry_path else _DEFAULT_REGISTRY
    registry = load_registry(str(reg_file))
    entry = (registry.get("models") or {}).get(model_id) or {}
    ver = str(entry.get("active") or "").strip()
    if not ver:
        raise ValueError(f"模型 {model_id!r} 未设置 active")
    return ver
