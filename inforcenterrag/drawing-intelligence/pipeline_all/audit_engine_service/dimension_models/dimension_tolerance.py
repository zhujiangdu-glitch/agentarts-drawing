# -*- coding: utf-8 -*-
"""尺寸公差模型（极限偏差 / 配合代号）。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, ClassVar, List, Optional

from .typing_compat import Self

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId
from .parse_utils import (
    RE_FIT_TOLERANCE,
    RE_SYMMETRIC_TOLERANCE,
    ParsedToleranceFields,
    assign_hole_shaft_fit_codes,
    deviation_string,
    format_deviation_from_float,
    is_vlm_tolerance,
    normalize_text,
    parse_deviation,
    parse_tolerance_from_raw_text,
    to_float,
    vlm_field,
)
from .registry import register_model

# 与 dimension_parameter_schema.tolerance_kinds 对齐；可并存（如对称+配合）
KIND_SYMMETRIC = "symmetric_tolerance"
KIND_ASYMMETRIC = "asymmetric_tolerance"
KIND_FIT = "fit_tolerance"

# VLM raw_text 约定：上下偏差用 ^{...}_{...}；分数配合用 \frac（不算非对称偏差形态）
_RE_LATEX_LIMIT_DEV = re.compile(
    r"\^\{[^}]*\}.*_\{[^}]*\}|_\{[^}]*\}.*\^\{[^}]*\}",
    re.DOTALL,
)


def _text_has_pm_mark(text: str) -> bool:
    raw = str(text or "")
    return "±" in raw or bool(re.search(r"(?<![A-Za-z])\+/\-(?!\w)", raw))


def _text_has_latex_limit_deviation(text: str) -> bool:
    """上下叠放极限偏差的 LaTeX（^{...}_{...}），不含配合 \\frac。"""
    return bool(_RE_LATEX_LIMIT_DEV.search(str(text or "")))


def classify_tolerance_kinds(
    *,
    upper_deviation_value: Optional[float] = None,
    lower_deviation_value: Optional[float] = None,
    fit_code: str = "",
    raw_text: str = "",
) -> List[str]:
    """
    由原文形态与配合代号推导尺寸公差标签（可多选）。

    - ``fit_tolerance``：存在配合代号
    - ``symmetric_tolerance``：原文含 ``±``（对称公差写法）
    - ``asymmetric_tolerance``：原文含极限偏差 LaTeX ``^{...}_{...}``（上下叠放）
    对称与非对称互斥（同时出现时优先 ``±``→对称）；配合可与二者之一并存。

    无形态标记时：回退到数值判定（上下偏差互为相反数→对称，否则有偏差→非对称）。
    """
    kinds: List[str] = []
    if str(fit_code or "").strip():
        kinds.append(KIND_FIT)

    text = str(raw_text or "")
    has_pm = _text_has_pm_mark(text)
    has_latex = _text_has_latex_limit_deviation(text)

    if has_pm:
        kinds.append(KIND_SYMMETRIC)
    elif has_latex:
        kinds.append(KIND_ASYMMETRIC)
    else:
        # 回退：仅有结构化偏差、原文未带 ± / LaTeX 时
        has_upper = upper_deviation_value is not None
        has_lower = lower_deviation_value is not None
        if has_upper or has_lower:
            if (
                has_upper
                and has_lower
                and abs(float(upper_deviation_value) + float(lower_deviation_value)) <= 1e-9
            ):
                kinds.append(KIND_SYMMETRIC)
            else:
                kinds.append(KIND_ASYMMETRIC)
    return kinds


@register_model
@dataclass
class DimensionToleranceModel(DimensionAnnotationBase):
    """
    尺寸公差模型（上下偏差、配合代号）。

    对应属性池 ``dimension_tolerance``。
    VLM ``type=dimension`` 时字段与 ``default.yaml`` 输出 schema 对齐；
    OCR 支持 ``26±0.1``、``∅50H7``、``Φ50H7/g6`` 等形态。
    可与 ``diameter`` 等符号类属性多标签共存。

    ``tolerance_kinds`` 为可叠加标签：对称公差 / 非对称公差 / 配合公差；
    对称看 ``±``，非对称看极限偏差 LaTeX ``^{}_{}``，配合看 ``fit_code``。
    """

    attribute_id: ClassVar[AttributeId] = AttributeId.DIMENSION_TOLERANCE

    prefix: str = field(
        default="",
        metadata={"description": "尺寸前缀，如 Φ、4-Φ；无则空串。"},
    )
    base_value: Optional[float] = field(
        default=None,
        metadata={"description": "基本尺寸数值。"},
    )
    fit_code: str = field(
        default="",
        metadata={"description": "配合代号，如 H7、g6；上下叠放分数形式为 H8/k6。"},
    )
    fit_codes: List[str] = field(
        default_factory=list,
        metadata={"description": "配合代号拆分列表（双代号时如 [H8, k6]）。"},
    )
    hole_fit_code: str = field(
        default="",
        metadata={"description": "孔配合代号；双代号时取前者，单代号时按大写字母判定。"},
    )
    shaft_fit_code: str = field(
        default="",
        metadata={"description": "轴配合代号；双代号时取后者，单代号时按小写字母判定。"},
    )
    upper_deviation: str = field(
        default="",
        metadata={"description": "上偏差原文字符串（VLM upper_val），含正负号，保留小数位。"},
    )
    lower_deviation: str = field(
        default="",
        metadata={"description": "下偏差原文字符串（VLM lower_val），含正负号，保留小数位。"},
    )
    upper_deviation_value: Optional[float] = field(
        default=None,
        metadata={"description": "上偏差数值。"},
    )
    lower_deviation_value: Optional[float] = field(
        default=None,
        metadata={"description": "下偏差数值。"},
    )
    tolerance_kinds: List[str] = field(
        default_factory=list,
        metadata={
            "description": (
                "公差标签（可并存）：symmetric_tolerance（原文含 ±）/ "
                "asymmetric_tolerance（原文含 ^{}_{} 极限偏差 LaTeX）/ "
                "fit_tolerance（有配合代号）。"
            )
        },
    )

    def parse(self) -> Self:
        """
        解析尺寸公差结构化参数。

        策略
        ----
        1. VLM ``type=dimension``：读 prefix / base_value / fit_code / upper_val / lower_val；
        2. OCR 对称公差：``基本尺寸±偏差``；
        3. OCR 配合代号：``基本尺寸+代号`` 或 ``Φ基本尺寸代号``；
        4. 推导 ``tolerance_kinds``（± / LaTeX / fit_code）。

        Returns
        -------
        DimensionToleranceModel
            自身；业务字段与 ``parse_ok`` 已更新。
        """
        self._reset_parse()
        self.tolerance_kinds = []
        if not self._parse_from_raw_text():
            if is_vlm_tolerance(self.raw_json):
                self._parse_from_vlm()
            else:
                self._parse_from_ocr()
        self._derive_tolerance_kinds()
        return self._finalize_parse()

    def _collect_raw_text_candidates(self) -> List[str]:
        """收集可用于解析的 raw_text 候选（去重、保序）。"""
        parts: List[str] = []
        seen: set[str] = set()

        def _add(val: Any) -> None:
            s = str(val or "").strip()
            if s and s not in seen:
                seen.add(s)
                parts.append(s)

        _add(self.raw_text)
        raw = self.raw_json if isinstance(self.raw_json, dict) else {}
        _add(raw.get("raw_text"))
        _add(raw.get("raw_latex"))
        if not parts:
            _add(self.text_for_parse())
        return parts

    def _apply_parsed_fields(self, parsed: ParsedToleranceFields) -> None:
        self.prefix = parsed.prefix.strip()
        self.base_value = to_float(parsed.base_value)
        self.fit_code = parsed.fit_code.strip()
        self._set_deviations(parsed.upper_val, parsed.lower_val)
        self._split_fit_codes()

    def _parse_from_raw_text(self) -> bool:
        """优先从 raw_text 规则解析；成功返回 True。"""
        for text in self._collect_raw_text_candidates():
            parsed = parse_tolerance_from_raw_text(text)
            if parsed.has_tolerance_info():
                self._apply_parsed_fields(parsed)
                return True
        return False

    def _has_tolerance_info(self) -> bool:
        if self.base_value is None:
            return False
        return (
            self.upper_deviation_value is not None
            or self.lower_deviation_value is not None
            or bool(self.fit_code)
        )

    def _set_deviations(self, upper_raw: Any, lower_raw: Any) -> None:
        self.upper_deviation = deviation_string(upper_raw)
        self.lower_deviation = deviation_string(lower_raw)
        self.upper_deviation_value = parse_deviation(upper_raw)
        self.lower_deviation_value = parse_deviation(lower_raw)

    def _parse_from_vlm(self) -> None:
        raw = self.raw_json or {}
        self.prefix = (vlm_field(raw, "prefix") or "").strip()
        self.base_value = to_float(vlm_field(raw, "base_value"))
        self.fit_code = (vlm_field(raw, "fit_code") or "").strip()
        self._set_deviations(vlm_field(raw, "upper_val"), vlm_field(raw, "lower_val"))
        self._split_fit_codes()

    def _parse_from_ocr(self) -> None:
        text = normalize_text(self.text_for_parse())
        if not text:
            return

        sym = RE_SYMMETRIC_TOLERANCE.search(text)
        if sym:
            self.prefix = (sym.group("prefix") or "").strip()
            self.base_value = to_float(sym.group("base"))
            tol = to_float(sym.group("tol"))
            if tol is not None:
                self._set_deviations(
                    format_deviation_from_float(tol),
                    format_deviation_from_float(-tol),
                )
            return

        fit = RE_FIT_TOLERANCE.match(text.replace(" ", ""))
        if fit:
            self.prefix = (fit.group("prefix") or "").strip()
            self.base_value = to_float(fit.group("base"))
            self.fit_code = fit.group("fit").replace(" ", "")
            self._split_fit_codes()

    def _split_fit_codes(self) -> None:
        if not self.fit_code:
            self.fit_codes = []
            self.hole_fit_code = ""
            self.shaft_fit_code = ""
            return
        parts = [p.strip() for p in self.fit_code.split("/") if p.strip()]
        self.fit_codes = parts if len(parts) > 1 else ([self.fit_code] if self.fit_code else [])
        self.hole_fit_code, self.shaft_fit_code = assign_hole_shaft_fit_codes(self.fit_codes)

    def _source_text_for_kinds(self) -> str:
        """优先 raw_text；VLM 时再拼 raw_json.raw_text，便于识别 ± / LaTeX。"""
        parts: List[str] = []
        if self.raw_text:
            parts.append(str(self.raw_text))
        raw = self.raw_json if isinstance(self.raw_json, dict) else {}
        jt = str(raw.get("raw_text") or raw.get("raw_latex") or "").strip()
        if jt and jt not in parts:
            parts.append(jt)
        return "\n".join(parts)

    def _derive_tolerance_kinds(self) -> None:
        self.tolerance_kinds = classify_tolerance_kinds(
            upper_deviation_value=self.upper_deviation_value,
            lower_deviation_value=self.lower_deviation_value,
            fit_code=self.fit_code,
            raw_text=self._source_text_for_kinds(),
        )
