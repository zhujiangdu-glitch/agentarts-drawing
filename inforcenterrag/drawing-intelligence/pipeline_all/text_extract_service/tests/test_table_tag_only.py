"""table-tag 旁路：mock VLM，校验规范化与 stage2 加载。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import pytest
from PIL import Image


def _make_stage2(tmp: Path) -> Path:
    stage2 = tmp / "page_001" / "stage2_crops"
    stage2.mkdir(parents=True)
    Image.new("RGB", (32, 24), color=(200, 200, 200)).save(stage2 / "crop_t1.png")
    Image.new("RGB", (16, 16), color=(40, 40, 40)).save(stage2 / "crop_n1.png")
    (stage2 / "crop_t1_meta.json").write_text(
        json.dumps(
            {
                "crop_id": "crop_t1",
                "region_type": "table",
                "crop_path": "crop_t1.png",
                "page_xyxy": [10, 10, 100, 80],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (stage2 / "crop_n1_meta.json").write_text(
        json.dumps(
            {
                "crop_id": "crop_n1",
                "region_type": "note",
                "crop_path": "crop_n1.png",
                "page_xyxy": [0, 0, 20, 20],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return tmp / "page_001"


def test_resolve_and_load_stage2(tmp_path: Path) -> None:
    from text_extract_service.pipeline.layout_ocr_vlm_pipeline import (
        load_crop_metas_from_stage2,
        resolve_page_dirs_for_table_tag,
    )

    page = _make_stage2(tmp_path)
    assert resolve_page_dirs_for_table_tag(page) == [page.resolve()]
    assert resolve_page_dirs_for_table_tag(tmp_path) == [page.resolve()]
    metas = load_crop_metas_from_stage2(page / "stage2_crops")
    assert {m["crop_id"] for m in metas} == {"crop_t1", "crop_n1"}


def test_tag_crops_with_vlm_mocked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from text_extract_service.pipeline import layout_ocr_vlm_pipeline as pipe

    page = _make_stage2(tmp_path)
    stage2 = page / "stage2_crops"
    metas = pipe.load_crop_metas_from_stage2(stage2)

    calls: List[Dict[str, Any]] = []

    def fake_vlm(*args: Any, **kwargs: Any):
        calls.append({"args": args, "kwargs": kwargs})
        return {"tags": ["标题栏", "明细栏"]}, {"latency_ms": 1}, "{}"

    monkeypatch.setattr(pipe, "_call_vlm_json", fake_vlm)
    monkeypatch.setattr(
        pipe,
        "load_table_tag_fewshot_images",
        lambda *a, **k: ([], []),
        raising=False,
    )
    # few-shot 模块可能在函数内 import；一并关掉
    try:
        import text_extract_service.pipeline.table_tag_fewshot as fs

        monkeypatch.setattr(fs, "fewshot_enabled", lambda: False)
        monkeypatch.setattr(fs, "load_table_tag_fewshot_images", lambda: ([], []))
    except Exception:
        pass

    out = pipe.tag_crops_with_vlm(
        crop_metas=metas,
        stage2=stage2,
        vlm_demo=object(),
        api_base="http://example/v1",
        model_name="mock",
        api_token="x",
        page_1based=1,
        total_pages=1,
    )
    assert out["tags_by_crop"]["crop_n1"] == ["technical_requirements"]
    assert out["tags_by_crop"]["crop_t1"] == ["title_block", "bom"]
    assert len(calls) == 1
    assert out["stats"]["table_tagged"] == 1
    assert out["stats"]["note"] == 1
