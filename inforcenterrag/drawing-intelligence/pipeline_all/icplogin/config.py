"""读取 license.yaml：数据库连接 + 许可中心。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional

import yaml

_CONFIG: Optional[dict] = None
_CONFIG_PATH: Optional[Path] = None


def config_search_paths(config_path: Optional[str] = None) -> list[Path]:
    paths: list[Path] = []
    if config_path:
        paths.append(Path(config_path).expanduser())
    env = os.getenv("LICENSE_CONFIG") or os.getenv("ICPLOGIN_CONFIG")
    if env:
        paths.append(Path(env).expanduser())
    here = Path(__file__).resolve().parent.parent
    cwd = Path.cwd()
    for root in (here, cwd):
        paths.append(root / "license.yaml")
        paths.append(root / "config" / "license.yaml")
    return paths


def resolve_config_path(config_path: Optional[str] = None) -> Path:
    seen: set[str] = set()
    for path in config_search_paths(config_path):
        resolved = path.resolve()
        key = str(resolved).lower()
        if key in seen:
            continue
        seen.add(key)
        if resolved.is_file():
            return resolved
    raise FileNotFoundError(
        "未找到 license.yaml。请在项目目录配置 database 与 license 段。"
    )


def load_config(config_path: Optional[str] = None) -> dict[str, Any]:
    global _CONFIG, _CONFIG_PATH
    path = resolve_config_path(config_path)
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError(f"配置格式错误：{path}")
    _CONFIG = data
    _CONFIG_PATH = path
    return data


def get_config(config_path: Optional[str] = None) -> dict[str, Any]:
    if config_path:
        return load_config(config_path)
    if _CONFIG is None:
        return load_config(config_path)
    return _CONFIG


def set_config(data: dict[str, Any], config_path: Optional[Path] = None) -> None:
    """注入已合并的配置（如 login.yaml + login.local.yaml）。"""
    global _CONFIG, _CONFIG_PATH
    if not isinstance(data, dict):
        raise ValueError("配置必须是 dict")
    _CONFIG = data
    _CONFIG_PATH = config_path.resolve() if config_path else None
