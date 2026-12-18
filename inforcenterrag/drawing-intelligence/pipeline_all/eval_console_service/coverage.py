"""GT 覆盖率矩阵：每张 drawing × GT-A～G + 打标 T。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from eval_console_service.gt_annotation_pack import has_annotation_parse_gt

GT_KEYS = ("A", "B", "C", "D", "E", "F", "G", "T", "ANN_PARSE")

GT_FILES = {
    "A": "layout.json",
    "B": "annotations.json",
    "D": "text_ocr.json",
    "E": "text_fields.json",
    "F": "annotation_ocr.json",
    "G": "annotation_vlm.json",
    "T": "table_tags.json",
}


def drawing_gt_flags(gt_dir: Path) -> Dict[str, Any]:
    """返回各 GT 是否存在及简要计数。"""
    flags: Dict[str, Any] = {k: {"present": False, "count": 0} for k in GT_KEYS}
    if not gt_dir.is_dir():
        return flags
    for key, name in GT_FILES.items():
        p = gt_dir / name
        yolo = gt_dir / name.replace(".json", ".yolo.txt")
        if p.is_file() or yolo.is_file():
            flags[key] = {
                "present": True,
                "count": 1,
                "path": str(p if p.is_file() else yolo),
            }
    audit = gt_dir / "audit"
    if audit.is_dir():
        n = sum(1 for x in audit.glob("*.json") if x.is_file())
        flags["C"] = {"present": n > 0, "count": n, "path": str(audit) if n else ""}
    pack = gt_dir / "annotation_parse.json"
    if pack.is_file() or has_annotation_parse_gt(gt_dir):
        flags["ANN_PARSE"] = {
            "present": True,
            "count": 1,
            "path": str(pack if pack.is_file() else gt_dir / "annotation_vlm.json"),
        }
    else:
        flags["ANN_PARSE"] = {"present": False, "count": 0}
    return flags


def coverage_matrix(dataset_root: Path, drawings: List[Dict[str, Any]]) -> Dict[str, Any]:
    rows = []
    totals = {k: 0 for k in GT_KEYS}
    for d in drawings:
        did = str(d.get("drawing_id") or "")
        gt_dir = dataset_root / "drawings" / did / "gt"
        flags = drawing_gt_flags(gt_dir)
        for k in GT_KEYS:
            if flags[k]["present"]:
                totals[k] += 1
        rows.append({"drawing_id": did, "gt": flags})
    n = len(rows) or 1
    summary = {
        k: {
            "drawings_with_gt": totals[k],
            "drawing_count": len(rows),
            "ratio": round(totals[k] / n, 3) if rows else 0.0,
        }
        for k in GT_KEYS
    }
    return {"keys": list(GT_KEYS), "rows": rows, "summary": summary}
