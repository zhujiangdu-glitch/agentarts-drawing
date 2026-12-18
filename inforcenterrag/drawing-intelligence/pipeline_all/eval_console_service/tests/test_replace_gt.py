"""替换同名 GT：覆盖 layout.json 并按框 IoU 迁移 table_tags。"""

from __future__ import annotations

import json

from eval_console_service.datasets import DatasetStore


def _layout(shapes):
    return json.dumps(
        {"version": "5.0.1", "flags": {}, "shapes": shapes, "imagePath": "part.png"},
        ensure_ascii=False,
    ).encode("utf-8")


def test_ingest_replace_layout_remaps_table_tags(tmp_path):
    store = DatasetStore(tmp_path)
    old = [
        {"label": "table", "points": [[0, 0], [50, 0], [50, 20], [0, 20]]},
        {"label": "table", "points": [[0, 40], [80, 40], [80, 80], [0, 80]]},
    ]
    r1 = store.ingest_bundle(
        dataset_id="ds1",
        files=[("part.png", b"fake-png"), ("part_layout.json", _layout(old))],
        create_if_missing=True,
        require_drawings=True,
        allow_existing=False,
    )
    assert len(r1["attached_gt"]) == 1
    store.save_table_tags(
        "ds1",
        "part",
        [
            {"gt_crop_id": "gta_0000", "tags": ["title_block"]},
            {"gt_crop_id": "gta_0001", "tags": ["bom"]},
        ],
    )

    new = [
        {"label": "drawing", "points": [[0, 0], [10, 10]]},
        {"label": "table", "points": [[0, 0], [50, 0], [50, 20], [0, 20]]},
        {"label": "table", "points": [[0, 40], [80, 40], [80, 80], [0, 80]]},
    ]
    r2 = store.ingest_bundle(
        dataset_id="ds1",
        files=[("part_layout.json", _layout(new))],
        create_if_missing=False,
        require_drawings=False,
        ignore_drawings=True,
    )
    info = r2["attached_gt"][0]
    assert info.get("replaced") is True
    assert info["table_tags_remap"]["remapped_n"] == 2
    tags = store.read_gt_json("ds1", "part", "table_tags.json")
    by = {c["gt_crop_id"]: c["tags"] for c in tags["crops"]}
    assert by["gta_0001"] == ["title_block"]
    assert by["gta_0002"] == ["bom"]
    layout = store.read_gt_json("ds1", "part", "layout.json")
    assert len(layout["shapes"]) == 3
