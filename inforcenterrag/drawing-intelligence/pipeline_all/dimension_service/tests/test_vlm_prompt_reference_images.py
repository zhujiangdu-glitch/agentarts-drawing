# -*- coding: utf-8 -*-
"""VLM 孔标注参考图与多模态 content 组装单测。"""

from __future__ import annotations

import sys
from pathlib import Path

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from dimension_service.config.loader import _build_vlm_prompt_reference_images
from dimension_service.modules.vlm.prompts import (
    VlmPromptReferenceImage,
    build_vlm_user_message_content,
)


def test_build_reference_images_for_hole():
    base = _PIPELINE_ALL / "dimension_service"
    refs = _build_vlm_prompt_reference_images(
        {
            "prompt_reference_images": {
                "孔标注": [
                    {
                        "image": "assets/vlm_references/reference_hole_symbols.png",
                        "caption": "对照图",
                    }
                ]
            }
        },
        base,
    )
    assert "孔标注" in refs
    assert len(refs["孔标注"]) == 1
    assert refs["孔标注"][0].path.name == "reference_hole_symbols.png"
    assert refs["孔标注"][0].caption == "对照图"


def test_message_content_order_with_reference():
    ref = VlmPromptReferenceImage(path=Path("/tmp/ref.png"), caption="符号对照")
    parts = build_vlm_user_message_content(
        user_text="任务说明",
        crop_image_url="data:image/png;base64,crop",
        reference_images=[ref],
        encode_reference_image=lambda _p: "data:image/png;base64,ref",
    )
    assert [p.get("type") for p in parts] == [
        "text",
        "text",
        "image_url",
        "text",
        "image_url",
    ]
    assert parts[0]["text"] == "任务说明"
    assert parts[1]["text"] == "符号对照"
    assert parts[2]["image_url"]["url"] == "data:image/png;base64,ref"
    assert "待测切片" in parts[3]["text"]
    assert parts[4]["image_url"]["url"] == "data:image/png;base64,crop"


def test_message_content_without_reference_unchanged_shape():
    parts = build_vlm_user_message_content(
        user_text="only task",
        crop_image_url="data:image/png;base64,crop",
        reference_images=[],
    )
    assert len(parts) == 2
    assert parts[0]["text"] == "only task"
    assert parts[1]["image_url"]["url"] == "data:image/png;base64,crop"
