from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_PARENT = Path(__file__).resolve().parent.parent


def _load_vlm_module():
    name = "_vlm_demo_module"
    if name in sys.modules:
        return sys.modules[name]
    path = _PARENT / "vlm调用demo.py"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载 VLM 模块: {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def get_vlm():
    return _load_vlm_module()
