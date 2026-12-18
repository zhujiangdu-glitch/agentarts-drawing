"""将 drawing-intelligence 中 model_crypto 核心模块编译为 .so（与 .py 同目录）。"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from setuptools import Extension, setup

try:
    from Cython.Build import cythonize
except ImportError as exc:
    raise SystemExit("请先安装: pip install Cython") from exc

ROOT = Path(__file__).resolve().parent
MODULE_DIR = (ROOT / "../drawing-intelligence/pipeline_all/pipeline_shared/model_crypto").resolve()
NAMES = ["weight_loader", "crypto", "license_client", "key_store"]

os.chdir(MODULE_DIR)
sys.path.insert(0, str(MODULE_DIR))

extensions = [Extension(name, [f"{name}.py"]) for name in NAMES]

setup(
    name="drawing-model-crypto-protected",
    ext_modules=cythonize(
        extensions,
        compiler_directives={"language_level": "3"},
        build_dir=str(MODULE_DIR.parent.parent / ".cython_build" / "model_crypto"),
    ),
    script_args=["build_ext", "--inplace"],
)

for name in NAMES:
    for so in MODULE_DIR.glob(f"{name}.cpython-*.so"):
        print(f"[OK] {so.name}")

build_dir = MODULE_DIR / "build"
if build_dir.is_dir():
    shutil.rmtree(build_dir)
