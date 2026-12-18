"""merge_policy 单元测试。"""

from __future__ import annotations

from dimension_service.dwg_drawing.ingest import CadAnnotation
from dimension_service.dwg_drawing.merge_policy import (
    all_cads_trusted,
    cad_in_trust_types,
    should_drop_unmatched_cad,
    yolo_class_requires_vlm,
)


def test_cad_in_trust_types_by_cad_type():
    cad = CadAnnotation(bbox_px=[0, 0, 1, 1], page_index=0, cad_type="Linear_Dimension")
    assert cad_in_trust_types(cad, frozenset({"linear_dimension"}))


def test_yolo_class_requires_vlm_exact_label():
    assert yolo_class_requires_vlm("孔标注", frozenset({"孔标注"}))
    assert not yolo_class_requires_vlm("孔标注", frozenset({"尺寸公差"}))


def test_should_drop_unmatched_cad_wildcard():
    cad = CadAnnotation(bbox_px=[0, 0, 1, 1], page_index=0, cad_type="roughness")
    assert should_drop_unmatched_cad(cad, frozenset({"*"}))
    assert not should_drop_unmatched_cad(cad, frozenset({"dimension"}))
    assert should_drop_unmatched_cad(cad, frozenset({"roughness"}))


def test_all_cads_trusted_false_if_one_outside():
    a = CadAnnotation(bbox_px=[0, 0, 1, 1], page_index=0, cad_type="diameter")
    b = CadAnnotation(bbox_px=[0, 0, 1, 1], page_index=0, cad_type="gdt")
    assert not all_cads_trusted([(a, 1.0), (b, 1.0)], frozenset({"diameter", "radius"}))
