"""标题栏/明细结构化清洗：变更表头剥离、第/共 张、多层重量列。"""

from __future__ import annotations

from text_extract_service.pipeline.layout_ocr_vlm_pipeline import (
    normalize_bom_nested_weight_keys,
    normalize_title_sheet_page_fields,
    sanitize_vlm_result_rows,
    strip_revision_headers_from_title_block,
)


def test_bom_nested_weight_keys() -> None:
    rows = [
        {"序号": "1", "单件": "1.91", "总计": "1.91", "名称": "支承头"},
    ]
    normalize_bom_nested_weight_keys(rows)
    assert "单件重量" in rows[0] and rows[0]["单件重量"] == "1.91"
    assert "总计重量" in rows[0] and rows[0]["总计重量"] == "1.91"
    assert "单件" not in rows[0]
    assert "总计" not in rows[0]


def test_expand_bom_dan_zong_zhong_from_ocr() -> None:
    from text_extract_service.pipeline.layout_ocr_vlm_pipeline import (
        expand_bom_dan_zong_zhong_from_ocr,
        shrink_bom_dan_zong_zhong_without_ocr,
    )

    rows = [{"序号": "1", "单重": "1.2", "总重": None, "备注": "x"}]
    # 分列单重/总重 + 标题栏「重量」：不扩
    expand_bom_dan_zong_zhong_from_ocr(
        rows, [{"text": "单重"}, {"text": "总重"}, {"text": "备注"}, {"text": "重量"}]
    )
    assert "单重" in rows[0] and "单重重量" not in rows[0]

    rows2 = [{"序号": "1", "单重": "1.2", "总重": None, "备注": "x"}]
    expand_bom_dan_zong_zhong_from_ocr(
        rows2,
        [{"text": "单重总重"}, {"text": "重"}, {"text": "备注"}],
    )
    assert rows2[0]["单重重量"] == "1.2"
    assert "总重重量" in rows2[0]
    assert "单重" not in rows2[0]

    # 粘连「单重总重」单独也够扩
    rows3 = [{"序号": "1", "单重": "1", "总重": "2"}]
    expand_bom_dan_zong_zhong_from_ocr(rows3, [{"text": "单重总重"}, {"text": "备注"}])
    assert "单重重量" in rows3[0]

    # VLM 臆造叠格、OCR 无证据 → 收回
    rows4 = [{"序号": "1", "单重重量": "1", "总重重量": "2", "备注": "x"}]
    shrink_bom_dan_zong_zhong_without_ocr(
        rows4, [{"text": "单重"}, {"text": "总重"}, {"text": "备注"}, {"text": "重量"}]
    )
    assert rows4[0]["单重"] == "1" and "单重重量" not in rows4[0]


def test_reorder_bom_remark_after_weight() -> None:
    from text_extract_service.pipeline.layout_ocr_vlm_pipeline import reorder_bom_remark_after_weight

    rows = [
        {
            "序号": "1",
            "单重": "1.01",
            "备注": "同MS",
            "总计重量": "1.01",
            "名称": "螺母",
        }
    ]
    reorder_bom_remark_after_weight(rows)
    keys = [k for k in rows[0].keys() if not str(k).startswith("_")]
    assert keys.index("备注") > keys.index("总计重量")
    assert keys.index("备注") > keys.index("单重")
    assert rows[0]["备注"] == "同MS"


def test_strip_revision_headers_from_title() -> None:
    result = {
        "title_block": [
            {"label": "重量", "value": "0.4"},
            {"label": "标记", "value": None},
            {"label": "处数", "value": None},
            {"label": "更改文件号", "value": ""},
            {"label": "签字", "value": None},
            {"label": "日期", "value": None},
            {"label": "比例", "value": "1:1"},
        ],
        "revisions": [
            {
                "标记": None,
                "处数": None,
                "更改文件号": None,
                "签字": None,
                "日期": None,
                "_header_only": True,
            }
        ],
    }
    strip_revision_headers_from_title_block(result)
    labels = [r.get("label") for r in result["title_block"]]
    # 「日期」保留（标题栏签名区也有）；变更列表头空值剥离
    assert labels == ["重量", "日期", "比例"]


def test_normalize_sheet_page_fields() -> None:
    rows = [
        {"label": "图号", "value": "D05.10-13"},
        {"label": "共", "value": "45"},
        {"label": "第", "value": None},
        {"label": "张", "value": None},
        {"label": "张", "value": None},
    ]
    out = normalize_title_sheet_page_fields(rows)
    by = {r["label"]: r.get("value") for r in out if isinstance(r, dict) and r.get("label")}
    assert by.get("图号") == "D05.10-13"
    assert by.get("共张") == "45"
    assert by.get("第张") is None
    assert "第" not in by and "共" not in by and "张" not in by


def test_sanitize_folds_page_fragments() -> None:
    raw = {
        "title_block": [
            {"label": "比例", "value": "1:1"},
            {"label": "第", "value": None},
            {"label": "共", "value": "2"},
            {"label": "张", "value": None},
            {"label": "页", "value": None},
        ],
        "revisions": [],
        "bom": [],
    }
    out = sanitize_vlm_result_rows(raw)
    labels = [r.get("label") for r in out["title_block"] if isinstance(r, dict)]
    assert "第" not in labels and "共" not in labels and "张" not in labels and "页" not in labels
    by = {r["label"]: r.get("value") for r in out["title_block"] if isinstance(r, dict)}
    assert "共张" in by or "共页" in by
    assert by.get("比例") == "1:1"

def test_sanitize_combines_all() -> None:
    raw = {
        "title_block": [
            {"label": "共", "value": "2"},
            {"label": "第", "value": "1"},
            {"label": "张", "value": None},
            {"label": "标记", "value": None},
            {"label": "重量", "value": "0.4"},
            {"label": "批 准", "value": None},
            {"label": "图 样 标 记", "value": "导 轨"},
        ],
        "revisions": [{"标记": None, "处数": None, "_header_only": True}],
        "bom": [{"序号": "1", "单件": "0.5", "总计": "1.0"}],
        "technical_requirements": [
            {"text": "其余√"},
            {"text": "6.3"},
            {"text": "1. 未注倒角"},
        ],
    }
    out = sanitize_vlm_result_rows(raw)
    labels = [r.get("label") for r in out["title_block"]]
    assert "标记" not in labels
    # 页次碎条合并为第张/共张
    assert "第" not in labels and "共" not in labels and "张" not in labels
    assert "第张" in labels and "共张" in labels
    # 纯中文撑格空格折叠
    assert "批准" in labels and "批 准" not in labels
    by = {r["label"]: r.get("value") for r in out["title_block"] if isinstance(r, dict)}
    assert by.get("图样标记") == "导轨"
    assert by.get("第张") == "1" and by.get("共张") == "2"
    assert out["bom"][0].get("单件重量") == "0.5"
    assert out["bom"][0].get("总计重量") == "1.0"
    assert out["revisions"][0].get("_header_only") is True
    assert "标记" not in out["revisions"][0]
    tech = [r.get("text") for r in out["technical_requirements"]]
    assert "其余6.3" in tech
    assert "其余√" not in tech
    assert "6.3" not in tech
    # 页次：sanitize 会合并碎条；本样例无正式「第/共」字样则保留或合并
    labels = [r.get("label") for r in out["title_block"]]
    assert "批准" in labels and "批 准" not in labels


def test_sanitize_keeps_ra_in_rest_roughness() -> None:
    """其余/其它小切图：保留 Ra 文本，只去掉图形符号。"""
    raw = {
        "title_block": [],
        "revisions": [],
        "bom": [],
        "technical_requirements": [
            {"text": "其余√"},
            {"text": "Ra12.5"},
            {"text": "其它 Ra6.3"},
        ],
    }
    out = sanitize_vlm_result_rows(raw)
    tech = [r.get("text") for r in out["technical_requirements"]]
    assert "其余Ra12.5" in tech
    assert "其它Ra6.3" in tech
    assert not any("√" in str(t) for t in tech)

def test_sanitize_revision_header_only_no_null_fake_row() -> None:
    """仅表头：保留 _header_only+_headers，不造各列为 null 的假内容行。"""
    raw = {
        "title_block": [],
        "revisions": [
            {
                "标记": None,
                "处数": None,
                "更改文件号": None,
                "签字": None,
                "日期": None,
                "_header_only": True,
            }
        ],
        "bom": [],
    }
    out = sanitize_vlm_result_rows(raw)
    assert len(out["revisions"]) == 1
    row = out["revisions"][0]
    assert row.get("_header_only") is True
    assert row.get("_headers") == ["标记", "处数", "更改文件号", "签字", "日期"]
    assert "标记" not in row  # 不再带假空值列


def test_sanitize_revision_blank_keys_fold_to_header_only_with_headers() -> None:
    """假空数据行（各列 null、无 _header_only）→ 折叠为单条 _header_only+_headers。"""
    raw = {
        "title_block": [],
        "revisions": [
            {"标记": None, "处数": "", "更改文件号": None, "签字": None, "日期": None},
            {"标记": None, "处数": None},
        ],
        "bom": [],
    }
    out = sanitize_vlm_result_rows(raw)
    assert len(out["revisions"]) == 1
    row = out["revisions"][0]
    assert row.get("_header_only") is True
    assert row.get("_headers") == ["标记", "处数", "更改文件号", "签字", "日期"]
    assert not any(k in row for k in ("标记", "处数", "更改文件号"))


def test_sanitize_revision_empty_array_stays_empty() -> None:
    """无列名线索的空数组无法臆造表头，保持 []（靠 prompt 约束勿交空）。"""
    out = sanitize_vlm_result_rows({"title_block": [], "revisions": [], "bom": []})
    assert out["revisions"] == []


def test_build_table_prompt_forbids_empty_revisions_array() -> None:
    from text_extract_service.pipeline.layout_ocr_vlm_pipeline import (
        build_table_grounded_vlm_prompt,
    )

    prompt = build_table_grounded_vlm_prompt(
        1,
        1,
        [],
        {},
        tags=["revisions"],
        crop_only=True,
    )
    assert "禁止**只交空数组" in prompt or "禁止只交空数组" in prompt
    assert "_header_only" in prompt and "_headers" in prompt
    assert "可见格必须输出" in prompt or "尽量抽全" in prompt

def test_sanitize_strips_bom_headers_from_title() -> None:
    raw = {
        "title_block": [
            {"label": "序号", "value": None},
            {"label": "代号", "value": None},
            {"label": "名称", "value": None},
            {"label": "数量", "value": None},
            {"label": "比例", "value": "1:3"},
            {"label": None, "value": "线架图"},
        ],
        "revisions": [],
        "bom": [],
    }
    out = sanitize_vlm_result_rows(raw)
    labels = [r.get("label") for r in out["title_block"] if isinstance(r, dict)]
    assert "序号" not in labels and "代号" not in labels and "名称" not in labels
    assert "比例" in labels


def test_sanitize_strips_paren_revision_headers_from_title() -> None:
    raw = {
        "title_block": [
            {"label": "（签名）", "value": None},
            {"label": "（年月日）", "value": None},
            {"label": "更改文件名", "value": None},
            {"label": "比例", "value": "1:1"},
            {"label": "日期", "value": None},
        ],
        "revisions": [{"_header_only": True, "_headers": ["标记", "签名", "年月日"]}],
        "bom": [],
    }
    out = sanitize_vlm_result_rows(raw)
    labels = [r.get("label") for r in out["title_block"] if isinstance(r, dict)]
    assert "（签名）" not in labels and "（年月日）" not in labels
    assert "更改文件名" not in labels
    assert "日期" in labels  # 标题栏空日期保留
    assert "比例" in labels

