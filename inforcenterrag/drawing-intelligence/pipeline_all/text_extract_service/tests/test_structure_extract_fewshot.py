"""Stage4b 结构化抽取 few-shot：按标签组合精确映射。"""

from __future__ import annotations

from text_extract_service.pipeline import structure_extract_fewshot as fs
from text_extract_service.pipeline.layout_ocr_vlm_pipeline import build_table_grounded_vlm_prompt


def test_combo_title_rev_header(monkeypatch, tmp_path):
    root = tmp_path / "fewshot"
    for sub in ("01_title_rev_header", "02_title_rev_bom"):
        d = root / sub
        d.mkdir(parents=True)
        (d / "image.png").write_bytes(
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00"
            b"\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        (d / "meta.json").write_text(
            f'{{"tags":[],"crop_files":["image.png"],"status":"ready","in_shot_set":true}}',
            encoding="utf-8",
        )
    monkeypatch.setenv("STRUCTURE_EXTRACT_FEWSHOT", "1")
    monkeypatch.setenv("STRUCTURE_EXTRACT_FEWSHOT_ROOT", str(root))
    fs.clear_structure_extract_fewshot_cache()
    uris, caps = fs.load_structure_extract_fewshot_for_tags(
        ["title_block", "revisions"], force_reload=True
    )
    assert len(uris) == 1
    assert caps[0]["subdir"] == "01_title_rev_header"


def test_combo_title_rev_bom(monkeypatch, tmp_path):
    root = tmp_path / "fewshot"
    for sub in ("01_title_rev_header", "02_title_rev_bom"):
        d = root / sub
        d.mkdir(parents=True)
        (d / "image.png").write_bytes(
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00"
            b"\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        (d / "meta.json").write_text(
            '{"crop_files":["image.png"],"status":"ready","in_shot_set":true}',
            encoding="utf-8",
        )
    monkeypatch.setenv("STRUCTURE_EXTRACT_FEWSHOT", "1")
    monkeypatch.setenv("STRUCTURE_EXTRACT_FEWSHOT_ROOT", str(root))
    fs.clear_structure_extract_fewshot_cache()
    uris, caps = fs.load_structure_extract_fewshot_for_tags(
        ["title_block", "revisions", "bom"], force_reload=True
    )
    assert len(uris) == 1
    assert caps[0]["subdir"] == "02_title_rev_bom"
    prompt = build_table_grounded_vlm_prompt(
        1, 1, [], {}, tags=["bom"], crop_only=True, fewshot_captions=caps
    )
    assert "视觉示例" in prompt


def test_structure_extract_fewshot_disabled(monkeypatch):
    monkeypatch.setenv("STRUCTURE_EXTRACT_FEWSHOT", "0")
    fs.clear_structure_extract_fewshot_cache()
    uris, caps = fs.load_structure_extract_fewshot_for_tags(["title_block"], force_reload=True)
    assert uris == [] and caps == []
