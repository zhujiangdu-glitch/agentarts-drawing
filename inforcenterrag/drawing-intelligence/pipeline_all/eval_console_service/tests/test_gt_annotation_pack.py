"""标注解析全量包拆分与入库。"""

from __future__ import annotations

import json
from pathlib import Path

from eval_console_service.gt_annotation_pack import (
    annotations_for_oracle_audit,
    is_annotation_parse_labelme,
    pack_to_unified_annotations,
    split_annotation_parse_pack,
    write_annotation_parse_bundle,
)
from eval_console_service.gt_naming import parse_gt_filename


SAMPLE = Path(
    "/home/ht/lmz/code/Langchain/InforCenterRAG/drawing-intelligence/"
    "tmp/标注信息解析模块全量真值示例/00_8TCX-A17002-5-20mm-00.json"
)


def test_parse_suffix_annotation_parse():
    info = parse_gt_filename("part_annotation_parse.json")
    assert info is not None
    assert info["gt_key"] == "ANN_PARSE"
    assert info["stem"] == "part"


def test_sample_is_annotation_parse_labelme():
    data = json.loads(SAMPLE.read_text(encoding="utf-8"))
    assert is_annotation_parse_labelme(data)


def test_split_and_unified_annotations(tmp_path: Path):
    data = json.loads(SAMPLE.read_text(encoding="utf-8"))
    split = split_annotation_parse_pack(data)
    assert split["summary"]["det_n"] >= 1
    assert split["summary"]["ocr_n"] >= 1
    info = write_annotation_parse_bundle(tmp_path, data, drawing_id="d1")
    assert (tmp_path / "annotation_parse.json").is_file()
    assert (tmp_path / "annotations.json").is_file()
    assert (tmp_path / "annotation_ocr.json").is_file()
    assert (tmp_path / "annotation_vlm.json").is_file()
    assert (tmp_path / "instances.json").is_file()
    assert info["summary"]["det_n"] == split["summary"]["det_n"]
    anns = annotations_for_oracle_audit(tmp_path)
    assert len(anns) == split["summary"]["det_n"] + split["summary"]["ocr_n"]
    yolo = [a for a in anns if a.get("source") == "YOLO"]
    assert yolo
    assert yolo[0].get("vlm_json") is not None or yolo[0].get("content")
    unified = pack_to_unified_annotations(data, materialize_crops=False)
    assert len(unified) == len(anns)
