"""YAML 配置加载：支持 ``_include`` 与深度合并（多服务共用 ``pipeline_all/config/``）。"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, MutableMapping, Set

try:
    import yaml
except ImportError as e:
    raise ImportError("请安装 PyYAML: pip install pyyaml") from e


def deep_merge(base: Dict[str, Any], overlay: Dict[str, Any]) -> Dict[str, Any]:
    """深度合并；overlay 中的键覆盖 base（dict 递归合并）。"""
    out = deepcopy(base)
    for key, val in overlay.items():
        if key in out and isinstance(out[key], dict) and isinstance(val, dict):
            out[key] = deep_merge(out[key], val)
        else:
            out[key] = deepcopy(val)
    return out


def load_yaml_with_includes(
    path: Path,
    *,
    _stack: Set[Path] | None = None,
) -> Dict[str, Any]:
    """加载 YAML；顶层 ``_include: shared.yaml`` 先合并被引用文件，再合并本文件。"""
    cfg_path = Path(path).expanduser().resolve()
    if not cfg_path.is_file():
        raise FileNotFoundError(f"配置文件不存在: {cfg_path}")

    stack = set(_stack or ())
    if cfg_path in stack:
        raise ValueError(f"配置 _include 循环引用: {cfg_path}")
    stack.add(cfg_path)

    with open(cfg_path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError(f"配置文件根节点须为 mapping: {cfg_path}")

    includes = data.pop("_include", None)
    merged: Dict[str, Any] = {}
    if includes is not None:
        items = [includes] if isinstance(includes, str) else list(includes)
        for inc in items:
            inc_path = (cfg_path.parent / str(inc)).resolve()
            # 可选本地密钥覆盖：*.local.yaml 不存在则跳过（便于 Git 入库与本机调试共存）
            if not inc_path.is_file():
                name = str(inc)
                if name.endswith(".local.yaml") or ".local." in Path(name).name:
                    continue
                raise FileNotFoundError(f"配置 _include 不存在: {inc_path}")
            merged = deep_merge(merged, load_yaml_with_includes(inc_path, _stack=stack))

    merged = deep_merge(merged, data)

    # 同目录 {stem}.local.yaml 最后覆盖（本机差异优先于入库默认值；含 _include 链内已加载的 local）
    local_path = cfg_path.with_name(f"{cfg_path.stem}.local.yaml")
    if local_path.is_file() and local_path.resolve() != cfg_path.resolve():
        with open(local_path, encoding="utf-8") as f:
            local_data = yaml.safe_load(f) or {}
        if isinstance(local_data, dict):
            local_data.pop("_include", None)
            merged = deep_merge(merged, local_data)

    return merged
