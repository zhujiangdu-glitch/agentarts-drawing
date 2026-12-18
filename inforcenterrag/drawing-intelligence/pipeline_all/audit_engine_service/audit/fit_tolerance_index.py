# -*- coding: utf-8 -*-
"""国标优选配合查表索引（图12/图13）。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TABLES_PATH = ROOT / "config" / "fit_tolerance_tables.yaml"

BASIS_HOLE = "hole_basis"
BASIS_SHAFT = "shaft_basis"

FIT_CLEARANCE = "clearance"
FIT_TRANSITION = "transition"
FIT_INTERFERENCE = "interference"

_BASIS_LABELS = {
    BASIS_HOLE: "基孔制",
    BASIS_SHAFT: "基轴制",
}

_PROPERTY_LABELS = {
    FIT_CLEARANCE: "间隙配合",
    FIT_TRANSITION: "过渡配合",
    FIT_INTERFERENCE: "过盈配合",
}


@dataclass(frozen=True)
class FitRecord:
    basis_system: str
    basic_code: str
    mate_code: str
    fit_property: str
    preferred: bool = False


@dataclass(frozen=True)
class FitPair:
    hole_code: str
    shaft_code: str
    fit_code: str = ""


class FitToleranceIndex:
    def __init__(self, records: List[FitRecord]) -> None:
        self._by_pair: Dict[Tuple[str, str, str], FitRecord] = {}
        for rec in records:
            key = (rec.basis_system, _norm_code(rec.basic_code), _norm_code(rec.mate_code))
            self._by_pair[key] = rec

    def lookup(self, *, basis_system: str, basic_code: str, mate_code: str) -> Optional[FitRecord]:
        return self._by_pair.get(
            (str(basis_system), _norm_code(basic_code), _norm_code(mate_code))
        )

    def lookup_pair(self, pair: FitPair) -> Optional[FitRecord]:
        hole = _norm_code(pair.hole_code)
        shaft = _norm_code(pair.shaft_code)
        if not hole or not shaft:
            return None
        rec = self.lookup(basis_system=BASIS_HOLE, basic_code=hole, mate_code=shaft)
        if rec:
            return rec
        return self.lookup(basis_system=BASIS_SHAFT, basic_code=shaft, mate_code=hole)


_index: Optional[FitToleranceIndex] = None


def _norm_code(code: Any) -> str:
    return str(code or "").strip().replace(" ", "")


def _load_yaml(path: Path) -> Dict[str, Any]:
    if yaml is None:
        raise RuntimeError("PyYAML 未安装，无法加载 fit_tolerance_tables.yaml")
    if not path.is_file():
        raise FileNotFoundError(f"配置文件不存在: {path}")
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_fit_tolerance_index(
    path: Path | None = None,
    *,
    reload: bool = False,
) -> FitToleranceIndex:
    global _index
    if _index is None or reload:
        doc = _load_yaml(path or DEFAULT_TABLES_PATH)
        records: List[FitRecord] = []
        for item in doc.get("entries") or []:
            if not isinstance(item, dict):
                continue
            records.append(
                FitRecord(
                    basis_system=str(item.get("basis_system") or ""),
                    basic_code=str(item.get("basic_code") or ""),
                    mate_code=str(item.get("mate_code") or ""),
                    fit_property=str(item.get("fit_property") or ""),
                    preferred=bool(item.get("preferred")),
                )
            )
        _index = FitToleranceIndex(records)
    return _index


def basis_system_label(value: str) -> str:
    return _BASIS_LABELS.get(str(value or ""), str(value or ""))


def fit_property_label(value: str) -> str:
    return _PROPERTY_LABELS.get(str(value or ""), str(value or ""))
