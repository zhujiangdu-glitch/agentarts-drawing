# -*- coding: utf-8 -*-
"""VLM 响应拆分 / JSON 提取单测。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from dimension_service.modules.vlm.parser import (  # noqa: E402
    find_first_json_object,
    normalize_vlm_output,
    split_vlm_response,
)


def test_split_latex_in_raw_text_not_truncated():
    raw = """【描述】
图中显示上下叠放偏差。

{
  "type": "dimension",
  "raw_text": "15.98^{+0.5}_{+0.3}",
  "prefix": "",
  "base_value": "15.98",
  "fit_code": "",
  "upper_val": "+0.5",
  "lower_val": "+0.3"
}
"""
    summary, payload = split_vlm_response(raw)
    assert "叠放" in (summary or "")
    obj = json.loads(payload)
    assert obj["type"] == "dimension"
    assert obj["raw_text"] == "15.98^{+0.5}_{+0.3}"
    assert obj["upper_val"] == "+0.5"


def test_split_markdown_fence_with_latex():
    raw = """【描述】偏差叠写。
```json
{
  "type": "dimension",
  "raw_text": "50^{+0.1}_{-0.1}",
  "prefix": "",
  "base_value": "50",
  "fit_code": "",
  "upper_val": "+0.1",
  "lower_val": "-0.1"
}
```
"""
    summary, payload = split_vlm_response(raw)
    assert summary
    obj = json.loads(payload)
    assert obj["raw_text"] == "50^{+0.1}_{-0.1}"


def test_find_first_skips_invalid_brace():
    s = '前缀 {+0.3} 后文\n{"type":"gdt","raw_text":"x"}'
    hit = find_first_json_object(s)
    assert hit is not None
    _, payload = hit
    assert json.loads(payload)["type"] == "gdt"


def test_normalize_keeps_dimension_with_latex():
    raw = """【描述】非对称公差。
{
  "type": "dimension",
  "raw_text": "15.98^{+0.5}_{+0.3}",
  "prefix": "",
  "base_value": "15.98",
  "fit_code": "",
  "upper_val": "+0.5",
  "lower_val": "+0.3"
}
"""
    # 不依赖完整 schema：关闭校验只测解析
    out, summary = normalize_vlm_output(
        raw,
        "尺寸公差",
        output_schema={},
        validate_output_schema=False,
    )
    assert out != "无"
    assert "15.98" in out
    assert summary


if __name__ == "__main__":
    test_split_latex_in_raw_text_not_truncated()
    test_split_markdown_fence_with_latex()
    test_find_first_skips_invalid_brace()
    test_normalize_keeps_dimension_with_latex()
    print("all ok")
