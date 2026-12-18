"""文本区域整区坐标测试。"""

from drawing_review_service.parse.text_regions import (
    cluster_and_merge_boxes,
    compute_text_area_regions,
    region_boxes_for_area,
)


def test_compute_text_area_regions_split_title_and_bom():
    crops = [
        {
            "crop_id": "table_00",
            "region_type": "table",
            "page_xyxy": [1000, 1300, 2400, 1700],
            "page_width": 2482,
            "page_height": 1755,
        },
        {
            "crop_id": "table_01",
            "region_type": "table",
            "page_xyxy": [1000, 900, 2400, 1200],
            "page_width": 2482,
            "page_height": 1755,
        },
    ]
    page_size = {"width": 2482, "height": 1755}
    title_block = [{"_source_crop": "table_00", "label": "重量", "value": "1.00"}]
    bom = [{"序号": "1", "_source_crop": "table_01"}]
    regions = compute_text_area_regions(
        crops,
        page_size,
        title_block=title_block,
        bom=bom,
    )
    assert regions["title_block"] != regions["bom"]
    assert region_boxes_for_area(regions, "title_block")[0][1] > 700
    assert region_boxes_for_area(regions, "bom")[0][1] < 700


def test_technical_requirements_cluster_distant_notes():
    crops = [
        {
            "crop_id": "note_00",
            "region_type": "note",
            "page_xyxy": [100, 140, 300, 400],
            "page_width": 2482,
            "page_height": 1755,
        },
        {
            "crop_id": "note_01",
            "region_type": "note",
            "page_xyxy": [2000, 140, 2300, 400],
            "page_width": 2482,
            "page_height": 1755,
        },
    ]
    page_size = {"width": 2482, "height": 1755}
    tech = [
        {"text": "技术要求1", "_source_crop": "note_00"},
        {"text": "技术要求2", "_source_crop": "note_01"},
    ]
    regions = compute_text_area_regions(
        crops,
        page_size,
        technical_requirements=tech,
        tech_gap_threshold=100.0,
    )
    boxes = region_boxes_for_area(regions, "technical_requirements")
    assert len(boxes) == 2


def test_cluster_and_merge_boxes_keeps_nearby():
    boxes = [
        [10.0, 10.0, 50.0, 50.0],
        [55.0, 10.0, 90.0, 50.0],
        [500.0, 500.0, 550.0, 550.0],
    ]
    out = cluster_and_merge_boxes(boxes, gap_threshold=100.0)
    assert len(out) == 2
    assert out[0][0] == 10.0
    assert out[0][2] == 90.0
    assert out[1][0] == 500.0
