"""table 打标后处理规则单测。"""

from __future__ import annotations

from text_extract_service.pipeline.table_tag_postprocess import (
    TagPostprocessConfig,
    apply_auto_fixes,
    detect_tag_anomalies,
    format_rejudge_prompt_block,
    ocr_has_bom_header_tokens,
    rejudge_targets,
)


def _meta(cid: str, xyxy, *, w=1000, h=1000):
    return {
        "crop_id": cid,
        "region_type": "table",
        "page_xyxy": list(xyxy),
        "page_width": w,
        "page_height": h,
        "crop_path": f"{cid}.png",
    }


def test_multi_title_and_title_only():
    cfg = TagPostprocessConfig(enabled=True)
    metas = [
        _meta("t1", [600, 700, 980, 980]),
        _meta("t2", [100, 100, 400, 400]),
    ]
    tags = {"t1": ["title_block"], "t2": ["title_block", "revisions"]}
    anoms = detect_tag_anomalies(crop_metas=metas, tags_by_crop=tags, cfg=cfg)
    rules = {(a.crop_id, a.rule) for a in anoms}
    assert ("t1", "multi_title_block") in rules
    assert ("t1", "title_only") in rules


def test_most_bottom_right_among_all_tables():
    """全页所有表一起评比：只对最右下那张触发 bottom_right_missing_title。"""
    cfg = TagPostprocessConfig(enabled=True)
    metas = [
        # 面积更大但更靠左下 —— 不应当选
        _meta("big_left", [50, 500, 700, 980]),
        # 面积较小但更靠右下 —— 应当选
        _meta("small_br", [720, 720, 980, 980]),
    ]
    tags = {"big_left": ["other"], "small_br": ["other"]}
    anoms = detect_tag_anomalies(crop_metas=metas, tags_by_crop=tags, cfg=cfg)
    br = [a for a in anoms if a.rule == "bottom_right_missing_title"]
    assert len(br) == 1
    assert br[0].crop_id == "small_br"


def test_single_table_left_of_center_not_br():
    """唯一表在全图中心左侧 → 无「最右下」（不在右下象限）。"""
    cfg = TagPostprocessConfig(enabled=True)
    metas = [_meta("left", [50, 600, 850, 980])]
    tags = {"left": ["other"]}
    anoms = detect_tag_anomalies(crop_metas=metas, tags_by_crop=tags, cfg=cfg)
    rules = {a.rule for a in anoms}
    assert "bottom_right_missing_title" not in rules
    assert "page_missing_title" in rules


def test_title_add_bom_ocr_auto():
    cfg = TagPostprocessConfig(enabled=True, title_add_bom_ocr_mode="auto")
    metas = [_meta("c1", [500, 600, 980, 980])]
    tags = {"c1": ["title_block", "revisions"]}
    ocr = {
        "c1": [
            {"text": "序号"},
            {"text": "名称"},
            {"text": "数量"},
            {"text": "材料"},
            {"text": "1"},
            {"text": "轴套"},
        ]
    }
    assert ocr_has_bom_header_tokens(ocr["c1"], min_hits=2) is True
    anoms = detect_tag_anomalies(
        crop_metas=metas, tags_by_crop=tags, cfg=cfg, ocr_by_crop=ocr
    )
    assert any(a.rule == "title_add_bom_ocr" and a.action == "auto_fix" for a in anoms)
    fixed = apply_auto_fixes(tags, anoms)
    assert "bom" in fixed["c1"]
    assert "title_block" in fixed["c1"]


def test_ocr_min_hits_threshold_configurable():
    metas = [_meta("c1", [500, 600, 980, 980])]
    tags = {"c1": ["title_block", "revisions"]}
    ocr = {"c1": [{"text": "序号"}, {"text": "轴套"}]}
    cfg_strict = TagPostprocessConfig(
        enabled=True,
        title_add_bom_ocr_mode="auto",
        title_add_bom_ocr_min_hits=2,
    )
    anoms = detect_tag_anomalies(
        crop_metas=metas, tags_by_crop=dict(tags), cfg=cfg_strict, ocr_by_crop=ocr
    )
    assert not any(a.rule == "title_add_bom_ocr" for a in anoms)

    cfg_loose = TagPostprocessConfig(
        enabled=True,
        title_add_bom_ocr_mode="auto",
        title_add_bom_ocr_min_hits=1,
    )
    anoms2 = detect_tag_anomalies(
        crop_metas=metas, tags_by_crop=dict(tags), cfg=cfg_loose, ocr_by_crop=ocr
    )
    assert any(a.rule == "title_add_bom_ocr" for a in anoms2)


def test_bom_vs_body_respects_min_hits():
    metas = [_meta("c1", [500, 600, 980, 980])]
    tags = {"c1": ["bom"]}
    ocr = {"c1": [{"text": "序号"}, {"text": "1"}]}
    cfg = TagPostprocessConfig(
        enabled=True,
        bom_vs_body_ocr_mode="auto",
        bom_vs_body_ocr_min_hits=2,
    )
    anoms = detect_tag_anomalies(
        crop_metas=metas, tags_by_crop=tags, cfg=cfg, ocr_by_crop=ocr
    )
    assert any(a.rule == "bom_vs_body_ocr" and a.action == "auto_fix" for a in anoms)


def test_page_missing_title_rejudge_other():
    cfg = TagPostprocessConfig(enabled=True)
    metas = [_meta("br", [600, 700, 980, 980])]
    tags = {"br": ["other"]}
    anoms = detect_tag_anomalies(crop_metas=metas, tags_by_crop=tags, cfg=cfg)
    assert any(a.rule == "page_missing_title" for a in anoms)
    assert "br" in rejudge_targets(anoms)


def test_rejudge_prompt():
    block = format_rejudge_prompt_block(["测试原因"])
    assert "后处理复判提示" in block
