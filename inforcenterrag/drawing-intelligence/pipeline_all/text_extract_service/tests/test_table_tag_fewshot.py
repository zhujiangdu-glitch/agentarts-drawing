"""table 打标轻量 few-shot 加载单测。"""

from __future__ import annotations

from text_extract_service.pipeline import table_tag_fewshot as fs
from text_extract_service.pipeline.layout_ocr_vlm_pipeline import build_table_tag_vlm_prompt


def _tiny_png(path):
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
        b"\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
    )


def test_light_fewshot_loads_overview_title_rev_and_bom_body(monkeypatch, tmp_path):
    root = tmp_path / "fewshot"
    root.mkdir()
    _tiny_png(root / "image.png")
    for sub, tags in (
        ("01_title_rev_header", ["title_block", "revisions"]),
        ("04_bom_body_only", ["bom_body_only"]),
    ):
        d = root / sub
        d.mkdir()
        _tiny_png(d / "image.png")
        (d / "meta.json").write_text(
            f'{{"tags":{tags!r},"crop_files":["image.png"],"status":"ready","in_shot_set":true}}'.replace(
                "'", '"'
            ),
            encoding="utf-8",
        )
    monkeypatch.setenv("TABLE_TAG_FEWSHOT", "1")
    monkeypatch.setenv("TABLE_TAG_FEWSHOT_ROOT", str(root))
    monkeypatch.setenv("TABLE_TAG_FEWSHOT_MODE", "light")
    fs.clear_fewshot_cache()
    uris, caps = fs.load_table_tag_fewshot_images(force_reload=True)
    assert len(uris) == 3
    assert caps[0]["role"] == "overview_legend"
    assert caps[1]["role"] == "pos_title_rev"
    assert caps[2]["role"] == "pos_bom_body_only"
    prompt = build_table_tag_vlm_prompt(1, 1, fewshot_captions=caps)
    assert "视觉示例" in prompt
    assert "最后一张" in prompt
    assert "推理步骤" in prompt


def test_rejudge_hints_in_prompt():
    prompt = build_table_tag_vlm_prompt(
        1,
        1,
        rejudge_hints=["同页出现多个 title_block，请重判。"],
    )
    assert "后处理复判提示" in prompt
    assert "title_block" in prompt


def test_fewshot_disabled_returns_empty(monkeypatch):
    monkeypatch.setenv("TABLE_TAG_FEWSHOT", "0")
    fs.clear_fewshot_cache()
    uris, caps = fs.load_table_tag_fewshot_images(force_reload=True)
    assert uris == []
    assert caps == []
