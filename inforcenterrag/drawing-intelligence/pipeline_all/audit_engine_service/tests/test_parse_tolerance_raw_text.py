# -*- coding: utf-8 -*-
"""尺寸公差 raw_text 规则解析单测。"""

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
)
from audit_engine_service.dimension_models.enums import Source  # noqa: E402
from audit_engine_service.dimension_models.parse_utils import (  # noqa: E402
    parse_tolerance_from_raw_text,
)


def _assert_parsed(
    raw_text: str,
    *,
    prefix: str = "",
    base_value: str = "",
    fit_code: str = "",
    upper_val: str = "",
    lower_val: str = "",
) -> None:
    p = parse_tolerance_from_raw_text(raw_text)
    assert p.prefix == prefix, (raw_text, p.prefix, prefix)
    assert p.base_value == base_value, (raw_text, p.base_value, base_value)
    assert p.fit_code == fit_code, (raw_text, p.fit_code, fit_code)
    assert p.upper_val == upper_val, (raw_text, p.upper_val, upper_val)
    assert p.lower_val == lower_val, (raw_text, p.lower_val, lower_val)
    assert p.has_tolerance_info()


def test_latex_asymmetric_plain():
    _assert_parsed(
        r"5^{+0.1}_{0}",
        base_value="5",
        upper_val="+0.1",
        lower_val="0",
    )


def test_latex_asymmetric_with_prefix():
    _assert_parsed(
        r"Φ173^{+0.2}_{0}",
        prefix="Φ",
        base_value="173",
        upper_val="+0.2",
        lower_val="0",
    )


def test_latex_asymmetric_diameter_fit_deviation():
    _assert_parsed(
        r"Φ30.80m6^{+0.05}_{-0.08}",
        prefix="Φ",
        base_value="30.80",
        fit_code="m6",
        upper_val="+0.05",
        lower_val="-0.08",
    )


def test_latex_asymmetric_outer_paren():
    _assert_parsed(
        r"Φ300f7(^{-0.056}_{-0.108})",
        prefix="Φ",
        base_value="300",
        fit_code="f7",
        upper_val="-0.056",
        lower_val="-0.108",
    )


def test_latex_frac_fit():
    _assert_parsed(
        r"Φ 100\frac{H3}{k4}",
        prefix="Φ",
        base_value="100",
        fit_code="H3/k4",
    )


def test_latex_phi_escape_normalized():
    _assert_parsed(
        r"\Phi 30.80^{+0.05}_{-0.08}",
        prefix="Φ",
        base_value="30.80",
        upper_val="+0.05",
        lower_val="-0.08",
    )


def test_ocr_symmetric_inline():
    _assert_parsed(
        "26±0.1",
        base_value="26",
        upper_val="+0.1",
        lower_val="-0.1",
    )


def test_ocr_symmetric_paren():
    _assert_parsed(
        "321(±0.01)",
        base_value="321",
        upper_val="+0.01",
        lower_val="-0.01",
    )


def test_ocr_diameter_symmetric():
    _assert_parsed(
        "Φ45.3±0.2",
        prefix="Φ",
        base_value="45.3",
        upper_val="+0.2",
        lower_val="-0.2",
    )


def test_ocr_fit_only():
    _assert_parsed(
        "Φ50H7",
        prefix="Φ",
        base_value="50",
        fit_code="H7",
    )


def test_ocr_dual_fit():
    _assert_parsed(
        "Φ50H7/g6",
        prefix="Φ",
        base_value="50",
        fit_code="H7/g6",
    )


def test_ocr_paren_fit():
    _assert_parsed(
        "321(H7/g6)",
        base_value="321",
        fit_code="H7/g6",
    )


def test_symmetric_with_trailing_fit():
    _assert_parsed(
        "50±0.05 H7",
        base_value="50",
        fit_code="H7",
        upper_val="+0.05",
        lower_val="-0.05",
    )


def test_trailing_note_stripped():
    p = parse_tolerance_from_raw_text("243(镀铬区)")
    assert not p.has_tolerance_info()


def test_model_vlm_raw_text_only():
    """仅 raw_text、无结构化字段时，模型应 parse_ok。"""
    m = DimensionToleranceModel(
        source=Source.YOLO,
        raw_text=r"Φ300f7(^{-0.056}_{-0.108})",
        raw_json={
            "type": "dimension",
            "raw_text": r"Φ300f7(^{-0.056}_{-0.108})",
        },
    )
    assert m.parse_ok
    assert m.base_value == 300.0
    assert m.fit_code == "f7"
    assert m.upper_deviation_value == -0.056
    assert m.lower_deviation_value == -0.108
    assert m.hole_fit_code == ""
    assert m.shaft_fit_code == "f7"
    assert KIND_FIT in m.tolerance_kinds
    assert KIND_ASYMMETRIC in m.tolerance_kinds


def test_model_ocr_symmetric_kinds():
    m = DimensionToleranceModel(raw_text="26±0.1", source=Source.OCR)
    assert m.parse_ok
    assert m.tolerance_kinds == [KIND_SYMMETRIC]


def test_model_frac_fit_kinds():
    m = DimensionToleranceModel(
        source=Source.YOLO,
        raw_text=r"Φ 100\frac{H3}{k4}",
        raw_json={"type": "dimension", "raw_text": r"Φ 100\frac{H3}{k4}"},
    )
    assert m.parse_ok
    assert m.fit_code == "H3/k4"
    assert m.tolerance_kinds == [KIND_FIT]
    assert m.hole_fit_code == "H3"
    assert m.shaft_fit_code == "k4"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("all ok")
