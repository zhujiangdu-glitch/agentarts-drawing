"""明细跨切片表头对齐 + 标题栏 OCR 索引并集。"""

from __future__ import annotations

from text_extract_service.pipeline.layout_ocr_vlm_pipeline import (
    TAG_BOM,
    TAG_BOM_BODY_ONLY,
    align_merged_bom_headers,
    finalize_vlm_result,
    merge_page_results,
    remap_bom_row_to_headers,
)


def test_remap_body_row_data_keys_to_headers() -> None:
    headers = ["序号", "图号或标准号", "名称", "材料", "数量", "单/总重量(kg)"]
    # 续列把单元格值误当成 key；key 顺序=列顺序，且常 key==value
    row = {
        "7-21": "7-21",
        "GF076-2-3": "GF076-2-3",
        "定制管Ø25X2.5 L=320": "定制管Ø25X2.5 L=320",
        "20": "20",
        "2": "2",
        "0.44": "0.44",
        "_source_crop": "table_01",
    }
    out = remap_bom_row_to_headers(row, headers)
    assert out["序号"] == "7-21"
    assert out["图号或标准号"] == "GF076-2-3"
    assert out["名称"] == "定制管Ø25X2.5 L=320"
    assert out["材料"] == "20"
    assert out.get("_header_remapped") is True
    assert "7-21" not in out


def test_align_merged_bom_headers_body_only_crop() -> None:
    merged = merge_page_results(
        [
            {
                "crop_id": "table_00",
                "region_type": "table",
                "tags": [TAG_BOM],
                "result": {
                    "bom": [
                        {
                            "序号": "7-1",
                            "图号或标准号": "GF076-2-3",
                            "名称": "支耳",
                            "材料": "Q235-A",
                            "数量": "2",
                            "单/总重量(kg)": "0.5",
                        }
                    ]
                },
            },
            {
                "crop_id": "table_01",
                "region_type": "table",
                "tags": [TAG_BOM_BODY_ONLY],
                "result": {
                    "bom": [
                        {
                            "7-21": "7-21",
                            "GF076-2-2": "GF076-2-2",
                            "定制管Ø25X2.5 L=320": "定制管Ø25X2.5 L=320",
                            "20": "20",
                            "2": "2",
                            "0.44": "0.44",
                        }
                    ]
                },
            },
        ]
    )
    align_merged_bom_headers(merged)  # merge 内已调用；再调一次应幂等
    assert len(merged["bom"]) == 2
    body = next(r for r in merged["bom"] if r.get("_source_crop") == "table_01")
    assert "序号" in body
    assert "7-21" not in body or body.get("_header_remapped")
    # 主列行保持合法表头
    main = next(r for r in merged["bom"] if r.get("_source_crop") == "table_00")
    assert main["名称"] == "支耳"


def test_align_body_alternate_headers_not_widen() -> None:
    """续表另造「图号/单重」且与主表头部分同名时，不得撑宽表头。"""
    merged = merge_page_results(
        [
            {
                "crop_id": "table_00",
                "region_type": "table",
                "tags": [TAG_BOM],
                "result": {
                    "bom": [
                        {
                            "序号": "7-1",
                            "图号或标准号": "A",
                            "名称": "支耳",
                            "材料": "Q235",
                            "数量": "2",
                            "单件重量": "0.5",
                            "总计重量": "1.0",
                            "备注": None,
                        }
                    ]
                },
            },
            {
                "crop_id": "table_01",
                "region_type": "table",
                "tags": [TAG_BOM_BODY_ONLY],
                "result": {
                    "bom": [
                        {
                            "序号": "7-11",
                            "图号": "GF076-2-3",
                            "名称": "导流筒 II",
                            "材料": "Q235-A",
                            "数量": "2",
                            "单重": "9.8",
                            "总重": "19.6",
                            "备注": None,
                        }
                    ]
                },
            },
        ]
    )
    body = next(r for r in merged["bom"] if r.get("_source_crop") == "table_01")
    assert "图号" not in body
    assert "单重" not in body
    assert body.get("图号或标准号") == "GF076-2-3"
    assert body.get("单件重量") == "9.8"
    all_keys = set()
    for r in merged["bom"]:
        all_keys |= {k for k in r if not str(k).startswith("_")}
    assert "图号" not in all_keys
    assert "单重" not in all_keys


def test_title_sheet_combined_ocr_line_di1zhang() -> None:
    """整格 OCR「第1张」单 id 也能绑到固定 key「第 张」。"""
    from text_extract_service.pipeline.layout_ocr_vlm_pipeline import (
        normalize_title_sheet_page_fields,
    )

    ocr_lines = [
        {"index": 1, "text": "第1张", "box_page_norm": [100, 200, 180, 230]},
        {"index": 2, "text": "共 张", "box_page_norm": [200, 200, 280, 230]},
    ]
    raw = {
        "title_block": [
            {"label": "第 张", "value": "1"},
            {"label": "共 张", "value": None},
        ]
    }
    out = finalize_vlm_result(raw, ocr_lines, 1000, 1000)
    by = {r["label"]: r for r in out["title_block"] if isinstance(r, dict)}
    assert 1 in (by["第 张"].get("ocr_line_indices") or [])
    assert by["第 张"].get("box_page_norm")
    assert 2 in (by["共 张"].get("ocr_line_indices") or [])

    # 碎条合并仅作可选工具；正式 sanitize 不再强制调用
    ocr_lines = [
        {"index": 1, "text": "比例", "box_page_norm": [10, 10, 40, 30]},
        {"index": 2, "text": "第", "box_page_norm": [100, 200, 120, 230]},
        {"index": 3, "text": "张", "box_page_norm": [140, 200, 160, 230]},
        {"index": 4, "text": "共", "box_page_norm": [200, 200, 220, 230]},
        {"index": 5, "text": "张", "box_page_norm": [240, 200, 260, 230]},
        {"index": 6, "text": "45", "box_page_norm": [210, 200, 235, 230]},
    ]
    frag = {
        "title_block": [
            {"label": "第", "value": None, "ocr_line_indices": [2]},
            {"label": "张", "value": None},
            {"label": "共", "value": "45", "ocr_line_indices": [4, 6]},
            {"label": "张", "value": None},
        ]
    }
    frag["title_block"] = normalize_title_sheet_page_fields(frag["title_block"])
    out = finalize_vlm_result(frag, ocr_lines, 1000, 1000)
    by = {r["label"]: r for r in out["title_block"] if isinstance(r, dict)}
    assert "第 张" in by and "共 张" in by
    assert by["共 张"].get("value") == "45"
    assert by["共 张"].get("box_page_norm")
    assert by["第 张"].get("box_page_norm")
    assert by["第 张"].get("ocr_line_indices")


def test_title_ocr_indices_union_label_and_value() -> None:
    ocr_lines = [
        {"index": 7, "text": "比例", "box_page_norm": [10, 10, 40, 30]},
        {"index": 8, "text": "1:5", "box_page_norm": [10, 40, 50, 70]},
    ]
    raw = {
        "title_block": [
            {"label": "比例", "value": "1:5", "ocr_line_indices": [8]},  # 只绑了 value
        ]
    }
    out = finalize_vlm_result(raw, ocr_lines, 100, 100)
    row = out["title_block"][0]
    assert 7 in row["ocr_line_indices"]
    assert 8 in row["ocr_line_indices"]
    bb = row["box_page_norm"]
    assert bb[1] <= 10 + 1  # 并集应盖到 label 顶部
    assert bb[3] >= 70 - 1


def test_title_ocr_indices_ignore_duplicate_revision_label() -> None:
    """同裁片变更表头与标题栏都有「重量」时，只框靠近 value 的那一处。"""
    ocr_lines = [
        {"index": 1, "text": "重量", "box_page_norm": [100, 100, 160, 130]},  # 变更栏
        {"index": 2, "text": "重量", "box_page_norm": [100, 400, 160, 430]},  # 标题栏
        {"index": 3, "text": "41.82", "box_page_norm": [100, 440, 180, 480]},
    ]
    raw = {
        "title_block": [
            {"label": "重量", "value": "41.82", "ocr_line_indices": [1, 2, 3]},  # VLM 误绑两处
        ]
    }
    out = finalize_vlm_result(raw, ocr_lines, 1000, 1000)
    row = out["title_block"][0]
    assert 3 in row["ocr_line_indices"]
    assert 2 in row["ocr_line_indices"]
    assert 1 not in row["ocr_line_indices"]


def test_bom_row_box_not_cumulative_across_shared_material() -> None:
    """多行共用材料「Q235」时，每行框应落在本行代号附近，不得并成逐级变大。"""
    ocr_lines = [
        {"index": 0, "text": "序号", "box_page_norm": [0, 300, 40, 330]},
        {"index": 1, "text": "1", "box_page_norm": [0, 200, 20, 230]},
        {"index": 2, "text": "D05-01", "box_page_norm": [40, 200, 120, 230]},
        {"index": 3, "text": "Q235", "box_page_norm": [200, 200, 260, 230]},
        {"index": 4, "text": "2", "box_page_norm": [0, 100, 20, 130]},
        {"index": 5, "text": "D05-02", "box_page_norm": [40, 100, 120, 130]},
        {"index": 6, "text": "Q235", "box_page_norm": [200, 100, 260, 130]},
        {"index": 7, "text": "3", "box_page_norm": [0, 0, 20, 30]},
        {"index": 8, "text": "D05-03", "box_page_norm": [40, 0, 120, 30]},
        {"index": 9, "text": "Q235", "box_page_norm": [200, 0, 260, 30]},
    ]
    # VLM 误把多行 indices 并进第 3 行
    raw = {
        "bom": [
            {
                "序号": "1",
                "代号": "D05-01",
                "材料": "Q235",
                "ocr_line_indices": [0, 1, 2, 3],
            },
            {
                "序号": "2",
                "代号": "D05-02",
                "材料": "Q235",
                "ocr_line_indices": [0, 1, 2, 3, 4, 5, 6],
            },
            {
                "序号": "3",
                "代号": "D05-03",
                "材料": "Q235",
                "ocr_line_indices": [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
            },
        ]
    }
    out = finalize_vlm_result(raw, ocr_lines, 1000, 1000)
    rows = out["bom"]
    # 第 3 行不应再覆盖第 1 行区域（y≈200）
    b2 = rows[2]["box_page_norm"]
    assert b2[3] < 80  # 只在顶部一行附近
    assert b2[1] < 50
    # 第 1 行不应伸到第 3 行
    b0 = rows[0]["box_page_norm"]
    assert b0[1] >= 150


def test_expand_merged_bom_boxes_x_to_crop() -> None:
    from text_extract_service.pipeline.layout_ocr_vlm_pipeline import (
        expand_merged_bom_boxes_x_to_crop,
    )

    merged = {
        "page_size": {"width": 1000, "height": 2000},
        "bom": [
            {
                "序号": "1",
                "名称": "板",
                "box_page_norm": [200.0, 500.0, 400.0, 520.0],
                "_source_crop": "table_00",
                # 列级框不应被改
                "序号_box_page_norm": [200.0, 500.0, 220.0, 520.0],
            }
        ],
        "revisions": [
            {
                "标记": "A",
                "box_page_norm": [10.0, 10.0, 30.0, 20.0],
                "_source_crop": "table_00",
            }
        ],
    }
    metas = [
        {
            "crop_id": "table_00",
            "page_xyxy": [50, 700, 900, 1000],
            "page_width": 1000,
            "page_height": 2000,
        }
    ]
    expand_merged_bom_boxes_x_to_crop(merged, metas)
    bb = merged["bom"][0]["box_page_norm"]
    # x → crop 左右（50/1000*1000=50, 900）；y 不变
    assert bb == [50.0, 500.0, 900.0, 520.0]
    assert merged["bom"][0]["序号_box_page_norm"] == [200.0, 500.0, 220.0, 520.0]
    # 变更栏不动
    assert merged["revisions"][0]["box_page_norm"] == [10.0, 10.0, 30.0, 20.0]
    # 幂等
    expand_merged_bom_boxes_x_to_crop(merged, metas)
    assert merged["bom"][0]["box_page_norm"] == [50.0, 500.0, 900.0, 520.0]
