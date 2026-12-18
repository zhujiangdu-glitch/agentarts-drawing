"""登录专用配置（与 license.yaml 分离）。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional

import yaml

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
_CONFIG_DIR = _PIPELINE_ALL / "config"


def login_config_search_paths(explicit: Optional[str] = None) -> list[Path]:
    paths: list[Path] = []
    if explicit:
        paths.append(Path(explicit).expanduser())
    env = os.getenv("LOGIN_CONFIG") or os.getenv("ICPLOGIN_CONFIG")
    if env:
        paths.append(Path(env).expanduser())
    for root in (_CONFIG_DIR, _PIPELINE_ALL, Path.cwd()):
        paths.append(root / "login.local.yaml")
        paths.append(root / "config" / "login.local.yaml")
        paths.append(root / "login.yaml")
        paths.append(root / "config" / "login.yaml")
    return paths


def resolve_login_config_path(explicit: Optional[str] = None) -> Path:
    seen: set[str] = set()
    for path in login_config_search_paths(explicit):
        resolved = path.resolve()
        key = str(resolved).lower()
        if key in seen:
            continue
        seen.add(key)
        if resolved.is_file():
            return resolved
    raise FileNotFoundError(
        "未找到登录配置文件。请在 pipeline_all/config/login.yaml 配置 database 与 login 段，"
        "或通过环境变量 LOGIN_CONFIG 指定路径。"
    )


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _load_yaml(path: Path) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError(f"登录配置格式错误：{path}")
    return data


def load_login_config(explicit: Optional[str] = None) -> dict[str, Any]:
    """加载 login.yaml，若存在 login.local.yaml 则浅层合并覆盖。"""
    base_path = _CONFIG_DIR / "login.yaml"
    local_path = _CONFIG_DIR / "login.local.yaml"
    if explicit:
        path = Path(explicit).expanduser()
        return _load_yaml(path.resolve())

    cfg: dict[str, Any] = {}
    if base_path.is_file():
        cfg = _load_yaml(base_path)
    elif (_PIPELINE_ALL / "login.yaml").is_file():
        cfg = _load_yaml(_PIPELINE_ALL / "login.yaml")
    else:
        resolve_login_config_path()

    if local_path.is_file():
        cfg = _deep_merge(cfg, _load_yaml(local_path))
    elif (_PIPELINE_ALL / "login.local.yaml").is_file():
        cfg = _deep_merge(cfg, _load_yaml(_PIPELINE_ALL / "login.local.yaml"))

    if not cfg:
        raise FileNotFoundError(
            "未找到登录配置文件。请创建 pipeline_all/config/login.yaml"
        )
    return cfg
