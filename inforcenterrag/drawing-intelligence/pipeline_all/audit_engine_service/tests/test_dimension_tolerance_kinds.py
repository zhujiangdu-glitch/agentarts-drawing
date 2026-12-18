# -*- coding: utf-8 -*-
"""尺寸公差 tolerance_kinds 推导单测。"""

from __future__ import annotations

import sys
from pathlib import Path

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from audit_engine_service.dimension_models.dimension_tolerance import (  # noqa: E402
    KIND_ASYMMETRIC,
    KIND_FIT,
    KIND_SYMMETRIC,
    DimensionToleranceModel,
    classify_tolerance_kinds,
)
from audit_engine_service.dimension_models.enums import Source  # noqa: E402


def test_classify_pm_is_symmetric():
    assert classify_tolerance_kinds(raw_text="26±0.1") == [KIND_SYMMETRIC]


def test_classify_latex_is_asymmetric():
    assert classify_tolerance_kinds(raw_text=r"\Phi 30.80^{+0.05}_{-0.08}") == [
        KIND_ASYMMETRIC
    ]


def test_classify_latex_numeric_symmetric_still_asymmetric_by_form():
    # 形态优先：即使数值互为相反数，LaTeX 叠写仍判非对称
    assert classify_tolerance_kinds(
        raw_text=r"50^{+0.1}_{-0.1}",
        upper_deviation_value=0.1,
        lower_deviation_value=-0.1,
    ) == [KIND_ASYMMETRIC]


def test_classify_fit_only():
    assert classify_tolerance_kinds(fit_code="H7") == [KIND_FIT]


def test_classify_fit_frac_not_asymmetric():
    # \frac 是配合叠写，不应单独打成非对称
    assert classify_tolerance_kinds(
        raw_text=r"\Phi 100\frac{H3}{k4}",
        fit_code="H3/k4",
    ) == [KIND_FIT]


def test_classify_pm_plus_fit():
    assert classify_tolerance_kinds(raw_text="50±0.05 H7", fit_code="H7") == [
        KIND_FIT,
        KIND_SYMMETRIC,
    ]


def test_classify_latex_plus_fit():
    assert classify_tolerance_kinds(
        raw_text=r"\Phi 50^{+0.1}_{0} H7",
        fit_code="H7",
    ) == [KIND_FIT, KIND_ASYMMETRIC]


def test_classify_numeric_fallback_symmetric():
    assert classify_tolerance_kinds(
        upper_deviation_value=0.1,
        lower_deviation_value=-0.1,
    ) == [KIND_SYMMETRIC]


def test_classify_numeric_fallback_asymmetric():
    assert classify_tolerance_kinds(
        upper_deviation_value=0.1,
        lower_deviation_value=0.0,
    ) == [KIND_ASYMMETRIC]


def test_parse_ocr_symmetric():
    m = DimensionToleranceModel(raw_text="26±0.1", source=Source.OCR)
    assert m.parse_ok
    assert m.tolerance_kinds == [KIND_SYMMETRIC]


def test_parse_ocr_fit():
    m = DimensionToleranceModel(raw_text="Φ50H7", source=Source.OCR)
    assert m.parse_ok
    assert m.tolerance_kinds == [KIND_FIT]


def test_parse_vlm_latex_asymmetric():
    m = DimensionToleranceModel(
        source=Source.YOLO,
        raw_text=r"\Phi 30.80^{+0.05}_{-0.08}",
        raw_json={
            "type": "dimension",
            "raw_text": r"\Phi 30.80^{+0.05}_{-0.08}",
        },
    )
    assert m.parse_ok
    assert m.base_value == 30.80
    assert m.upper_deviation_value == 0.05
    assert m.lower_deviation_value == -0.08
    assert KIND_ASYMMETRIC in m.tolerance_kinds
    assert KIND_SYMMETRIC not in m.tolerance_kinds
    assert "tolerance_kinds" in m.to_dict()


def test_parse_vlm_raw_text_overrides_bad_structured_fields():
    """raw_text 优先；结构化字段错误时不应覆盖规则解析结果。"""
    m = DimensionToleranceModel(
        source=Source.YOLO,
        raw_text=r"5^{+0.1}_{0}",
        raw_json={
            "type": "dimension",
            "raw_text": r"5^{+0.1}_{0}",
            "prefix": "WRONG",
            "base_value": "999",
            "upper_val": "+9",
            "lower_val": "-9",
        },
    )
    assert m.parse_ok
    assert m.base_value == 5.0
    assert m.upper_deviation_value == 0.1
    assert m.lower_deviation_value == 0.0
    assert m.prefix == ""


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("all ok")
