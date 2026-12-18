"""调用 paper2slices 切片流水线。

切片库物理位置：``standard_service/paper2slices/``（``creat_md``）。
旧路径 ``pipeline_all/paper2slices`` 保留为 symlink，便于 CLI / 文档兼容。
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict, Tuple

logger = logging.getLogger(__name__)

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
# 优先归位路径；旧顶层目录（常为 symlink）作兼容
_PAPER2SLICES_CANDIDATES = (
    _PIPELINE_ALL / "standard_service" / "paper2slices",
    _PIPELINE_ALL / "paper2slices",
)


def _resolve_paper2slices() -> Path:
    for cand in _PAPER2SLICES_CANDIDATES:
        if (cand / "creat_md").is_dir():
            return cand.resolve()
    raise FileNotFoundError(
        "未找到 paper2slices/creat_md；已尝试: "
        + ", ".join(str(p) for p in _PAPER2SLICES_CANDIDATES)
    )


def _ensure_paper2slices_path() -> None:
    root = str(_resolve_paper2slices())
    if root not in sys.path:
        sys.path.insert(0, root)


def run_standard_slice(pdf_path: Path, output_dir: Path) -> Tuple[Path, Dict[str, Any]]:
    """对标准 PDF 执行章节切片，返回 manifest 路径与摘要。"""
    if str(_PIPELINE_ALL) not in sys.path:
        sys.path.insert(0, str(_PIPELINE_ALL))
    from models_cache.bootstrap import apply_models_cache

    apply_models_cache()
    _ensure_paper2slices_path()
    from creat_md.config import SliceConfig
    from creat_md.slice_pipeline import run_slice_pipeline

    output_dir.mkdir(parents=True, exist_ok=True)
    cfg = SliceConfig(skip_page_classify=False, classify_workers=4)
    manifest_path = run_slice_pipeline(pdf_path, output_dir, cfg=cfg)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    summary = {
        "slice_count": int(manifest.get("slice_count") or len(manifest.get("slices") or [])),
        "asset_count": int(manifest.get("asset_count") or 0),
        "body_page_indices": manifest.get("body_page_indices") or [],
        "document": manifest.get("document") or pdf_path.stem,
    }
    logger.info("标准切片完成: %s slices=%s", pdf_path.name, summary["slice_count"])
    return manifest_path, summary
