"""OCR 后处理文本纠错单测。"""
from __future__ import annotations

from modules.ocr.postprocess import (
    apply_text_corrections,
    correct_strip_leading_minus,
    postprocess_ocr_results,
)


class TestStripLeadingMinus:
    def test_strip_hyphen_prefix(self):
        assert correct_strip_leading_minus("-100") == "100"

    def test_strip_unicode_minus(self):
        assert correct_strip_leading_minus("−72.5") == "72.5"
        assert correct_strip_leading_minus("－30") == "30"

    def test_strip_with_spaces(self):
        assert correct_strip_leading_minus("  - 96") == "96"

    def test_no_change_without_leading_minus(self):
        assert correct_strip_leading_minus("100") == "100"
        assert correct_strip_leading_minus("±0.03") == "±0.03"
        assert correct_strip_leading_minus("-") == "-"

    def test_apply_in_postprocess_pipeline(self):
        rows, report = postprocess_ocr_results(
            ["-100", "-72.5", "65"],
            [[0, 0, 10, 10], [0, 0, 10, 10], [0, 0, 10, 10]],
            [0.9, 0.9, 0.9],
            {
                "enabled": True,
                "text_corrections": {
                    "enabled": True,
                    "shi_to_plus_minus": {"enabled": False},
                    "strip_leading_minus": {"enabled": True},
                },
                "artifact_filter": {"enabled": False},
                "overlap_dedup": {"enabled": False},
                "nested_dedup": {"enabled": False},
            },
        )
        assert [r["text"] for r in rows] == ["100", "72.5", "65"]
        assert report["text_corrections"]["strip_leading_minus"]["total_corrected"] == 2

    def test_disabled_skips_correction(self):
        rows = [{"text": "-100", "box": [0, 0, 10, 10], "score": 0.9}]
        out, report = apply_text_corrections(
            rows,
            {
                "enabled": True,
                "text_corrections": {
                    "enabled": True,
                    "strip_leading_minus": {"enabled": False},
                },
            },
        )
        assert out[0]["text"] == "-100"
        assert report["strip_leading_minus"]["total_corrected"] == 0
