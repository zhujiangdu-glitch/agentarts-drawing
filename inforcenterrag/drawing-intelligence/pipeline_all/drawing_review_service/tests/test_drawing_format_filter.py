"""审查图纸格式与任务 media_type 匹配。"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from drawing_review_service.rules.drawing_format import (
    filter_rule_ids_by_drawing_format,
    job_drawing_format,
    rule_supports_drawing_format,
)


@dataclass
class _Rule:
    rule_id: str
    enabled: bool = True
    drawing_formats: List[str] = field(default_factory=lambda: ["PDF"])


class _Registry:
    def __init__(self, rules):
        self._rules = {r.rule_id: r for r in rules}

    def get_rule(self, rule_id: str) -> Optional[_Rule]:
        return self._rules.get(rule_id)


def test_job_drawing_format_mapping():
    assert job_drawing_format("dwg") == "DWG"
    assert job_drawing_format("pdf") == "PDF"
    assert job_drawing_format("prt") == "Prt"
    assert job_drawing_format("image") == "PDF"


def test_filter_rule_ids_by_drawing_format():
    reg = _Registry(
        [
            _Rule("pdf_only", drawing_formats=["PDF"]),
            _Rule("dwg_only", drawing_formats=["DWG"]),
            _Rule("both", drawing_formats=["PDF", "DWG"]),
            _Rule("disabled", enabled=False, drawing_formats=["DWG"]),
        ]
    )
    kept = filter_rule_ids_by_drawing_format(
        reg,
        ["pdf_only", "dwg_only", "both", "disabled", "missing"],
        "dwg",
    )
    assert kept == ["dwg_only", "both"]


def test_rule_supports_drawing_format_defaults_pdf():
    rule = _Rule("x", drawing_formats=[])
    assert rule_supports_drawing_format(rule, "PDF")
