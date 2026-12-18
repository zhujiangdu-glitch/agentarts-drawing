"""dimension_models 对接 DI 解析产物的冒烟测试。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from audit_engine_service.adapters.di_dimension_parse import (
    parse_dimension_row,
    parse_dimension_task_result,
    summarize_parse_results,
)


def test_parse_linear_dimension_row():
    results = parse_dimension_row(
        {
            "index": 1,
            "source": "OCR",
            "content": "35",
            "dimension_attribute_ids": ["linear_dimension"],
        }
    )
    assert len(results) == 1
    assert results[0]["parse_ok"] is True
    assert results[0]["params"].get("linear_value") == 35.0


def test_parse_linear_dimension_min_max_suffix():
    results = parse_dimension_row(
        {
            "index": 2,
            "source": "OCR",
            "content": "3.56min",
            "dimension_attribute_ids": ["linear_dimension"],
        }
    )
    assert len(results) == 1
    assert results[0]["parse_ok"] is True
    assert results[0]["params"].get("linear_value") == 3.56


def test_parse_legacy_asymmetric_alias():
    results = parse_dimension_row(
        {
            "index": 1,
            "source": "YOLO",
            "content": "31^{+0.10}_{+0.05}",
            "vlm_json": {
                "type": "dimension",
                "raw_text": "31^{+0.10}_{+0.05}",
                "base_value": "31",
                "upper_val": "+0.10",
                "lower_val": "+0.05",
            },
            "dimension_attribute_ids": ["asymmetric_tolerance"],
        }
    )
    assert len(results) == 1
    assert results[0]["normalized_attribute_id"] == "dimension_tolerance"
    assert results[0]["parse_ok"] is True


def test_parse_existing_dimension_tasks_if_present():
    tasks_dir = _PIPELINE_ALL / "dimension_service" / "data" / "tasks"
    paths = sorted(tasks_dir.glob("*.json")) if tasks_dir.is_dir() else []
    if not paths:
        return
    items = []
    for p in paths:
        items.extend(parse_dimension_task_result(json.loads(p.read_text(encoding="utf-8"))))
    if not items:
        return
    summary = summarize_parse_results(items)
    assert summary["total"] > 0
    # 现有样例应大部分可解析；允许少量数据质量失败
    assert summary["ok_rate"] >= 0.9
