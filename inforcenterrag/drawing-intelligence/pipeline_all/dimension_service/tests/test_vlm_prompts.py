# -*- coding: utf-8 -*-
"""VLM user_text 组装单测。"""

from __future__ import annotations

import sys
from pathlib import Path

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from dimension_service.modules.vlm.prompts import (
    _DEFAULT_USER_PROMPT_PREFIX,
    _DEFAULT_USER_PROMPT_SEPARATOR,
    build_vlm_user_text,
)


def test_build_vlm_user_text_uses_class_label_mapping():
    task = "【类别核验】：请输出 JSON"
    text = build_vlm_user_text(
        class_name="hole",
        confidence=0.912,
        task_text=task,
        prefix_template=_DEFAULT_USER_PROMPT_PREFIX,
        prefix_separator=_DEFAULT_USER_PROMPT_SEPARATOR,
        class_name_labels={"hole": "多行复合孔标注"},
    )
    assert "「多行复合孔标注」(置信度 0.912)" in text
    assert text.endswith(task)
    assert "--------------------" in text


def test_build_vlm_user_text_falls_back_to_class_name():
    text = build_vlm_user_text(
        class_name="unknown_cls",
        confidence=0.5,
        task_text="task",
        prefix_template=_DEFAULT_USER_PROMPT_PREFIX,
        prefix_separator=_DEFAULT_USER_PROMPT_SEPARATOR,
        class_name_labels={},
    )
    assert "「unknown_cls」(置信度 0.500)" in text


def test_build_vlm_prompts_appends_json_footer():
    from dimension_service.config.loader import _build_vlm_prompts

    prompts, default = _build_vlm_prompts(
        {
            "prompts_by_class": {"孔标注": "任务正文"},
            "prompt_default": "默认任务",
            "json_rule_footer": "JSON 规则",
        }
    )
    assert "任务正文" in prompts["孔标注"]
    assert prompts["孔标注"].endswith("JSON 规则")
    assert "默认任务" in default
    assert default.endswith("JSON 规则")


def test_build_vlm_user_text_task_with_braces_not_formatted():
    task = '输出 {"type": "hole"} 格式'
    text = build_vlm_user_text(
        class_name="hole",
        confidence=1.0,
        task_text=task,
        prefix_template=_DEFAULT_USER_PROMPT_PREFIX,
        prefix_separator="\n---\n",
        class_name_labels={"hole": "孔"},
    )
    assert task in text
    assert "---" in text
