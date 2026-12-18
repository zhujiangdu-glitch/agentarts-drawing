"""LabelMe JSON 导入为 GT-A（layout）或 GT-B（annotations）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Literal

from eval_console_service.gt_instances import build_instances_from_gt_b


GtKind = Literal["A", "B"]


def import_labelme(
    dataset_root: Path,
    drawing_id: str,
    labelme_bytes: bytes,
    *,
    kind: GtKind,
) -> Dict[str, Any]:
    """将 LabelMe 原样写入 gt/layout.json 或 gt/annotations.json。"""
    try:
        data = json.loads(labelme_bytes.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"非法 LabelMe JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("LabelMe 根节点须为对象")
    if "shapes" not in data:
        raise ValueError("LabelMe 缺少 shapes")
    gt_dir = dataset_root / "drawings" / drawing_id / "gt"
    gt_dir.mkdir(parents=True, exist_ok=True)
    name = "layout.json" if kind == "A" else "annotations.json"
    path = gt_dir / name
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    out: Dict[str, Any] = {
        "drawing_id": drawing_id,
        "gt": kind,
        "path": str(path),
        "shape_count": len(data.get("shapes") or []),
    }
    if kind == "B":
        # 保留已有 OCR 区挂载
        ocr_path = gt_dir / "ocr_regions.json"
        regions = None
        if ocr_path.is_file():
            try:
                stored = json.loads(ocr_path.read_text(encoding="utf-8"))
                if isinstance(stored, dict):
                    regions = list(stored.get("regions") or [])
            except Exception:  # noqa: BLE001
                regions = None
        inst = build_instances_from_gt_b(data, drawing_id=drawing_id, ocr_regions=regions)
        inst_path = gt_dir / "instances.json"
        inst_path.write_text(json.dumps(inst, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        out["instances"] = inst.get("summary")
        out["instances_path"] = str(inst_path)
    return out


def copy_gt_file(
    dataset_root: Path,
    drawing_id: str,
    *,
    filename: str,
    content: bytes,
) -> Path:
    gt_dir = dataset_root / "drawings" / drawing_id / "gt"
    gt_dir.mkdir(parents=True, exist_ok=True)
    path = gt_dir / filename
    path.write_bytes(content)
    return path
