"""仓库路径与运行时数据目录。"""

from __future__ import annotations

import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_DIR.parent
WEB_DIR = PACKAGE_DIR / "web"
PARSE_SRC = REPO_ROOT / "drawing_parse_service" / "src"
PIPELINE_ALL = REPO_ROOT / "drawing-intelligence" / "pipeline_all"

PDF_DPI = 150


def data_dir() -> Path:
    """识图运行时目录。测试可通过 ``DRAWING_RECOGNIZE_DATA`` 改到临时目录。"""
    raw = os.environ.get("DRAWING_RECOGNIZE_DATA", "").strip()
    path = Path(raw).expanduser() if raw else PACKAGE_DIR / "data"
    path.mkdir(parents=True, exist_ok=True)
    return path.resolve()


def ensure_sys_path(path: Path) -> None:
    import sys

    text = str(path.resolve())
    if text not in sys.path:
        sys.path.insert(0, text)


def ensure_parse_src() -> None:
    """使 ``dimension_service`` 可从识图服务进程内导入。"""
    ensure_sys_path(PARSE_SRC)


def ensure_pipeline_all() -> None:
    """使 ``text_extract_service`` 可从识图服务进程内导入。"""
    ensure_sys_path(PIPELINE_ALL)


def resolve_under_data(raw_path: str) -> Path:
    """把相对路径解析到数据目录内。绝对路径也必须落在该目录下。"""
    root = data_dir()
    raw = Path(raw_path).expanduser()
    path = raw.resolve() if raw.is_absolute() else (root / raw).resolve()
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"文件不在识图暂存目录内: {path}") from exc
    if not path.is_file():
        raise ValueError(f"文件不存在: {path}")
    return path


def to_data_relative(path: Path | str) -> str:
    """数据目录内的文件用相对路径表示，分隔符固定为 ``/``。"""
    root = data_dir()
    resolved = Path(path).expanduser().resolve()
    rel = resolved.relative_to(root)
    return rel.as_posix()


def relativize_data_paths(value: object) -> object:
    """响应里落在数据目录中的绝对路径改成相对路径。"""
    if isinstance(value, dict):
        return {key: relativize_data_paths(item) for key, item in value.items()}
    if isinstance(value, list):
        return [relativize_data_paths(item) for item in value]
    if isinstance(value, str):
        return _as_data_relative(value)
    return value


def _as_data_relative(text: str) -> str:
    raw = text.strip()
    if not raw or "\n" in raw or len(raw) > 500:
        return text
    path = Path(raw)
    if not path.is_absolute():
        return text
    try:
        rel = path.resolve().relative_to(data_dir())
    except (ValueError, OSError):
        return text
    return rel.as_posix()
