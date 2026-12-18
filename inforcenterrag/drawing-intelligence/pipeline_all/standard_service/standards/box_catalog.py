"""切片版面框目录：为抽取 VLM 提供稳定 box_id，并支持按 id 裁图。

框来自 layout/res_page_{n}.json；id 形如 p{page}_{seq:03d}。
仅收录文字类与图/表类（含题注类），便于「以表 X 为准」类要求同时引用正文框与表框。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

# 参与「标框」的版面标签
TEXT_LABELS = frozenset({"text", "paragraph_title"})
VISUAL_LABELS = frozenset(
    {"image", "chart", "table", "figure_title", "table_title"}
)
CATALOG_LABELS = TEXT_LABELS | VISUAL_LABELS

# 单切片写入 prompt 的上限，避免清单过长
DEFAULT_MAX_BOXES = 48


def resolve_layout_dir(slice_output_dir: Path, manifest: Optional[Dict[str, Any]] = None) -> Path:
    """优先用 slice_output/layout；兼容 manifest 里的绝对 layout_dir。"""
    local = slice_output_dir / "layout"
    if local.is_dir():
        return local
    if manifest:
        raw = str(manifest.get("layout_dir") or "").strip()
        if raw:
            p = Path(raw)
            if p.is_dir():
                return p
    return local


def resolve_render_page(slice_output_dir: Path, page_index: int) -> Path:
    """整页渲染图（与 layout 坐标同源）。"""
    return slice_output_dir / "_work" / "render" / f"page_{int(page_index):04d}.jpg"


def _page_range(entry: Dict[str, Any]) -> Tuple[int, int]:
    pr = entry.get("page_range") or [0, 0]
    if not isinstance(pr, (list, tuple)) or len(pr) < 2:
        return 0, 0
    return int(pr[0]), int(pr[1])


def _load_page_boxes(layout_dir: Path, page_index: int) -> List[Dict[str, Any]]:
    path = layout_dir / f"res_page_{page_index}.json"
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        logger.warning("读取版面失败 %s: %s", path, e)
        return []
    raw = data.get("boxes") or []
    out: List[Dict[str, Any]] = []
    for b in raw:
        if not isinstance(b, dict):
            continue
        label = str(b.get("label") or "").strip()
        if label not in CATALOG_LABELS:
            continue
        coord = b.get("coordinate") or b.get("coord") or []
        if len(coord) < 4:
            continue
        try:
            box = [int(round(float(coord[i]))) for i in range(4)]
        except (TypeError, ValueError):
            continue
        x1, y1, x2, y2 = box
        if x2 <= x1 or y2 <= y1:
            continue
        out.append(
            {
                "label": label,
                "score": float(b.get("score") or 0),
                "box": [x1, y1, x2, y2],
                "page_index": page_index,
                "kind": "text" if label in TEXT_LABELS else "visual",
            }
        )
    out.sort(key=lambda x: (x["box"][1], x["box"][0]))
    return out


def build_box_catalog_for_slice(
    entry: Dict[str, Any],
    slice_output_dir: Path,
    *,
    manifest: Optional[Dict[str, Any]] = None,
    max_boxes: int = DEFAULT_MAX_BOXES,
) -> List[Dict[str, Any]]:
    """为切片 page_range 内版面框分配稳定 id，返回 catalog 列表。"""
    layout_dir = resolve_layout_dir(slice_output_dir, manifest)
    if not layout_dir.is_dir():
        return []
    start, end = _page_range(entry)
    if end < start:
        start, end = end, start
    catalog: List[Dict[str, Any]] = []
    for page in range(start, end + 1):
        page_boxes = _load_page_boxes(layout_dir, page)
        for i, item in enumerate(page_boxes):
            box_id = f"p{page}_{i:03d}"
            catalog.append(
                {
                    "box_id": box_id,
                    "page_index": page,
                    "label": item["label"],
                    "kind": item["kind"],
                    "score": item["score"],
                    "box": item["box"],
                }
            )
    if len(catalog) > max_boxes:
        # 优先保留 visual（表/图）+ 靠前的 text，避免表被截掉
        visuals = [c for c in catalog if c["kind"] == "visual"]
        texts = [c for c in catalog if c["kind"] == "text"]
        keep_v = visuals[: max(8, max_boxes // 3)]
        remain = max_boxes - len(keep_v)
        catalog = keep_v + texts[:remain]
        catalog.sort(key=lambda c: (c["page_index"], c["box"][1], c["box"][0]))
    return catalog


def format_box_catalog_for_prompt(catalog: Sequence[Dict[str, Any]]) -> str:
    """紧凑清单：id / 类型 / 页 / 大致竖直位置（上中下）。"""
    if not catalog:
        return "（本切片无可用版面框）"
    # 按页估算上中下
    by_page: Dict[int, List[Dict[str, Any]]] = {}
    for c in catalog:
        by_page.setdefault(int(c["page_index"]), []).append(c)

    lines: List[str] = []
    for page, items in sorted(by_page.items()):
        ys = [it["box"][1] for it in items]
        y_min, y_max = min(ys), max(ys) if ys else (0, 1)
        span = max(y_max - y_min, 1)

        def _band(y: int) -> str:
            t = (y - y_min) / span
            if t < 0.33:
                return "上"
            if t < 0.66:
                return "中"
            return "下"

        for it in items:
            kind_zh = "文字" if it["kind"] == "text" else "图/表"
            lines.append(
                f"- {it['box_id']}: {kind_zh}/{it['label']} · 第{page}页 · {_band(it['box'][1])}"
            )
    return "\n".join(lines)


def catalog_by_id(catalog: Sequence[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    return {str(c["box_id"]): c for c in catalog if c.get("box_id")}


def normalize_box_id_list(raw: Any) -> List[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        parts = [x.strip() for x in raw.replace("，", ",").split(",")]
        return [p for p in parts if p]
    if isinstance(raw, list):
        out: List[str] = []
        for x in raw:
            s = str(x or "").strip()
            if s:
                out.append(s)
        return out
    return []
