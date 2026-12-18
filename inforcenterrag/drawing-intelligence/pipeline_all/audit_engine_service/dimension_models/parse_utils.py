# -*- coding: utf-8 -*-
"""尺寸解析共用工具（供各模型 ``parse()`` 调用，非独立提取层）。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, List, Mapping, Optional

_RE_WS = re.compile(r"\s+")
RE_REFERENCE_WHOLE = re.compile(r"^\(\s*[\d.]+\s*\)$")
RE_TRAILING_NOTE_SUFFIX = re.compile(
    r"^(?P<core>.+?)\s*\(\s*(?P<note>[^)]+)\s*\)\s*$"
)
RE_TRAILING_NOTE_NUMERIC_ONLY = re.compile(r"^[\d.\s]+$")
# 尾部括号内为公差/配合代号（如 321(±0.01)、321(H7/g6)），不是工艺附注
RE_TRAILING_PAREN_TOLERANCE = re.compile(
    r"^(?:"
    r"±\s*\d+(?:\.\d+)?"
    r"|"
    r"[+\−\-]\s*\d+(?:\.\d+)?(?:\s*/\s*[+\−\-]?\s*\d+(?:\.\d+)?)?"
    r"|"
    r"(?:H|h|JS|js|K|k|N|n|P|p|R|r|S|s|U|u|V|v|Y|y|Z|z|F|f|G|g|M|m|C|c|D|d|E|e)\d{1,2}"
    r"(?:\s*/\s*(?:H|h|JS|js|K|k|N|n|P|p|R|r|S|s|U|u|V|v|Y|y|Z|z|F|f|G|g|M|m|C|c|D|d|E|e)\d{1,2})?"
    r")$",
    re.IGNORECASE,
)

# OCR 常见形态
RE_DIAMETER = re.compile(r"[Φ∅⌀φ]\s*(\d+\.?\d*)")
RE_RADIUS = re.compile(r"(?:^|[^a-zA-Z])R(\d+\.?\d*)")
RE_SPHERE_DIAMETER = re.compile(r"S[Φ∅⌀φ]\s*(\d+\.?\d*)")
RE_SPHERE_RADIUS = re.compile(r"SR(\d+\.?\d*)")
# 倒角 C 型：C2、10-C0.20（仅宽度）
RE_CHAMFER_C = re.compile(
    r"(?:"
    r"(?:^|[^A-Za-z\-])C"
    r"|"
    r"\d+-C"
    r")"
    r"(\d+\.?\d*)"
)
# 倒角 宽×角°（可选数量×宽×角°）；空格可有可无
RE_CHAMFER_WIDTH_ANGLE = re.compile(
    r"(?:(?P<qty>\d+\.?\d*)\s*[xX×]\s*)?"
    r"(?P<width>\d+\.?\d*)\s*[xX×]\s*"
    r"(?P<angle>\d+\.?\d*)\s*°"
)
# 兼容旧名
RE_CHAMFER = RE_CHAMFER_C
# 角度：可选数量前缀（2- / 2处）+ 度[°] + 可选分[′] + 可选秒[″]
# 分/秒符号兼容：′ ' ＇ 分；″ " ＂ '' 秒
RE_ANGLE = re.compile(
    r"(?:"
    r"\d+\.?\d*\s*(?:处|[-－—])\s*"
    r")?"
    r"(?P<deg>\d+\.?\d*)\s*°"
    r"(?:\s*(?P<minute>\d+\.?\d*)\s*(?:[′'＇]|分))?"
    r"(?:\s*(?P<second>\d+\.?\d*)\s*(?:[″\"＂]|''|秒))?"
)
# 锥度 OCR：△1:5、锥度 1:10、C1:5（含冒号，区别于倒角 C2）
RE_TAPER = re.compile(
    r"(?:锥度|△)\s*(?:C\s*)?(?:(\d+(?:\.\d+)?)\s*:\s*)?(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
RE_TAPER_C_RATIO = re.compile(
    r"(?:^|[^A-Za-z])C\s*(\d+(?:\.\d+)?)\s*:\s*(\d+(?:\.\d+)?)",
)
# 斜度 OCR：∠1:10、斜度 1:6（需符号/字样，避免裸 1:N 误匹配视图比例）
RE_SLOPE = re.compile(
    r"(?:斜度|∠)\s*(?:(\d+(?:\.\d+)?)\s*:\s*)?(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
# VLM / 裸比例：1:10、1：10（全角冒号）
RE_RATIO_PAIR = re.compile(
    r"(\d+(?:\.\d+)?)\s*[:：]\s*(\d+(?:\.\d+)?)",
)
RE_RATIO_SINGLE = re.compile(r"^(\d+(?:\.\d+)?)$")
# 锥度/斜度标注方向（OCR 可见箭头或方位词）
_RATIO_DIRECTION_MARKERS = (
    ("←", "左"),
    ("→", "右"),
    ("↑", "上"),
    ("↓", "下"),
    ("↖", "左上"),
    ("↗", "右上"),
    ("↙", "左下"),
    ("↘", "右下"),
    ("左", "左"),
    ("右", "右"),
    ("上", "上"),
    ("下", "下"),
)
# 均布 OCR：EQS、均布；可选后跟数值
RE_EQS_MARKER = re.compile(r"EQS|均布", re.IGNORECASE)
RE_EQS_VALUE = re.compile(r"(?:均布|EQS)\s*(\d+(?:\.\d+)?)", re.IGNORECASE)
RE_ARC = re.compile(r"⌒\s*(\d+\.?\d*)")
RE_SQUARE = re.compile(r"□\s*(\d+\.?\d*)")
RE_LINEAR = re.compile(r"^[\d.]+$")
# 线性尺寸 OCR：纯数字 + 极限后缀 min/max（如 3.56min、7max；min 常为角度分符号 ′ 误识）
RE_LINEAR_LIMIT = re.compile(
    r"^(?P<value>\d+(?:\.\d+)?)(?:min|max)$",
    re.IGNORECASE,
)
RE_THICKNESS = re.compile(r"(?:^|[^A-Za-z])t\s*=?\s*(\d+\.?\d*)", re.IGNORECASE)
RE_THICKNESS_ZH = re.compile(r"厚度\s*(\d+\.?\d*)")
RE_REFERENCE = re.compile(r"\(\s*(\d+\.?\d*)\s*\)")
RE_NUMBER = re.compile(r"\d+\.?\d*")
# 尺寸公差 OCR：基本尺寸 ± 对称偏差（如 26±0.1、∅45.3±0.2）
RE_SYMMETRIC_TOLERANCE = re.compile(
    r"(?:(?P<prefix>(?:\d+\s*[-－—]\s*)?[Φ∅⌀φ]\s*))?"
    r"(?P<base>\d+\.?\d*)\s*±\s*(?P<tol>\d+\.?\d*)"
)
# 尺寸公差 OCR：基本尺寸 + 配合代号（如 ∅50h6、46N6、Φ50H7/g6）
RE_FIT_TOLERANCE = re.compile(
    r"^(?:(?P<prefix>(?:\d+\s*[-－—]\s*)?[Φ∅⌀φ]\s*))?"
    r"(?P<base>\d+\.?\d*)\s*"
    r"(?P<fit>[A-Za-z]{1,3}\d{1,2}(?:\s*/\s*[A-Za-z]{1,3}\d{1,2})?)$"
)
# VLM LaTeX：叠放极限偏差（^{上}_{下} 或 _{下}^{上}，可外包括号）
RE_LATEX_DEV_SUFFIX = re.compile(
    r"(?:"
    r"\(\s*\^\{(?P<upper_a>[^}]*)\}_\{(?P<lower_a>[^}]*)\}\s*\)"
    r"|"
    r"\^\{(?P<upper_b>[^}]*)\}_\{(?P<lower_b>[^}]*)\}"
    r"|"
    r"\(\s*_\{(?P<lower_c>[^}]*)\}\^\{(?P<upper_c>[^}]*)\}\s*\)"
    r"|"
    r"_\{(?P<lower_d>[^}]*)\}\^\{(?P<upper_d>[^}]*)\}"
    r")\s*$",
)
# VLM LaTeX：上下叠放分数配合代号 \frac{H8}{k6}
RE_LATEX_FRAC_FIT = re.compile(r"\\frac\{([^}]*)\}\{([^}]*)\}")
# 主体尾部：前缀 + 基本尺寸 + 可选连写配合代号
RE_TOLERANCE_BODY_TAIL = re.compile(
    r"^(?P<prefix>.*?)"
    r"(?P<base>\d+(?:\.\d+)?(?:°)?)"
    r"(?P<fit>[A-Za-z]{1,3}\d{1,2}(?:/[A-Za-z]{1,3}\d{1,2})?)?"
    r"\s*$",
    re.UNICODE,
)
# 括号包裹配合代号：321(H7/g6)
RE_PAREN_FIT_TOLERANCE = re.compile(
    r"^(?:(?P<prefix>.*?)(?P<base>\d+(?:\.\d+)?))\(\s*"
    r"(?P<fit>[A-Za-z]{1,3}\d{1,2}(?:\s*/\s*[A-Za-z]{1,3}\d{1,2})?)\s*\)$"
)
# 括号包裹对称公差：321(±0.01)
RE_PAREN_SYMMETRIC_TOLERANCE = re.compile(
    r"^(?:(?P<prefix>.*?)(?P<base>\d+(?:\.\d+)?))\(\s*±\s*(?P<tol>\d+(?:\.\d+)?)\s*\)$"
)


@dataclass
class ParsedToleranceFields:
    """从 raw_text 解析出的尺寸公差字段（与 VLM schema 键名对齐）。"""

    prefix: str = ""
    base_value: str = ""
    fit_code: str = ""
    upper_val: str = ""
    lower_val: str = ""

    def has_tolerance_info(self) -> bool:
        """是否具备 parse_ok 所需的公差信息（基本尺寸 + 偏差或配合）。"""
        if not str(self.base_value or "").strip():
            return False
        return bool(
            str(self.upper_val or "").strip()
            or str(self.lower_val or "").strip()
            or str(self.fit_code or "").strip()
        )
# 孔标注 OCR：数量-规格（如 4-∅3贯穿、4-Φ6 完全贯穿）
RE_HOLE_OCR = re.compile(
    r"^(\d+)\s*[-－—]\s*[Φ∅⌀φ]?\s*(\d+\.?\d*)(.*)$",
    re.UNICODE,
)
RE_HOLE_DIAMETER = re.compile(r"[Φ∅⌀φ]\s*(\d+\.?\d*)")
RE_HOLE_THREAD = re.compile(
    r"(?:"
    r"\d+\s*[xX×]\s*M\s*\d+(?:\.\d+)?(?:\s*[×xX]\s*\d+(?:\.\d+)?)?"
    r"|"
    r"(?:^|[^A-Za-z])M\s*\d+(?:\.\d+)?(?:\s*[×xX]\s*\d+(?:\.\d+)?)?"
    r")",
    re.IGNORECASE,
)
_HOLE_THROUGH_KEYWORDS = ("完全贯穿", "贯穿", "通孔", "THRU", "thru")
RE_HOLE_QTY_PREFIX = re.compile(r"^(\d+)\s*(?:[-－—]|[xX×]\s*)")


def normalize_text(text: str) -> str:
    """
    归一化尺寸原文：统一括号全半角、直径符号、压缩空白。

    Parameters
    ----------
    text :
        OCR 或 VLM 可读串。

    Returns
    -------
    str
        归一化后的字符串。
    """
    s = (text or "").strip()
    s = s.replace("（", "(").replace("）", ")")
    s = s.replace("\\Phi", "Φ")
    for old in ("∅", "⌀", "φ"):
        s = s.replace(old, "Φ")
    return _RE_WS.sub(" ", s)


def split_trailing_note(text: str) -> tuple[str, str]:
    """
    拆分尾部括号附注，返回 (用于匹配/解析的主体, trailing_note)。

    整段为参考尺寸 ``(65)``、括号内仅为数字（如 ``2×(50.5)`` 的 ``(50.5)``）
    或 ``2×(50.5)`` 整体不拆；尾部括号为公差/配合代号（如 ``321(±0.01)``、``321(H7)``）
    也不拆；仅当尾部括号含文字说明时剥离附注（如 ``243(镀铬区)``）。
    """
    s = normalize_text(text)
    if not s:
        return "", ""
    if RE_REFERENCE_WHOLE.match(s):
        return s, ""
    m = RE_TRAILING_NOTE_SUFFIX.match(s)
    if not m:
        return s, ""
    note = m.group("note").strip()
    if not note or RE_TRAILING_NOTE_NUMERIC_ONLY.match(note):
        return s, ""
    if RE_TRAILING_PAREN_TOLERANCE.match(note):
        return s, ""
    # LaTeX 叠放偏差括号（^{-..}_{..}）属于公差本体，不是工艺附注
    if re.search(r"\^\{[^}]*\}_\{[^}]*\}|_\{[^}]*\}\^\{[^}]*\}", note):
        return s, ""
    core = m.group("core").strip()
    if not core:
        return s, ""
    return core, note


def parse_linear_value(text: str) -> Optional[float]:
    """解析线性尺寸数值：纯数字或带 min/max 极限后缀。"""
    s = normalize_text(text)
    if RE_LINEAR.match(s):
        return to_float(s)
    m = RE_LINEAR_LIMIT.match(s)
    if m:
        return to_float(m.group("value"))
    return None


def peel_trailing_note_for_match(text: str) -> str:
    """分类/解析用：去掉尾部括号附注后的主体文本。"""
    core, _ = split_trailing_note(text)
    return core


def _extract_latex_deviation_suffix(text: str) -> tuple[str, str, str]:
    """剥离尾部 LaTeX 叠放偏差，返回 (剩余主体, upper_val, lower_val)。"""
    m = RE_LATEX_DEV_SUFFIX.search(text)
    if not m:
        return text, "", ""
    upper = (
        m.group("upper_a")
        or m.group("upper_b")
        or m.group("upper_c")
        or m.group("upper_d")
        or ""
    ).strip()
    lower = (
        m.group("lower_a")
        or m.group("lower_b")
        or m.group("lower_c")
        or m.group("lower_d")
        or ""
    ).strip()
    body = text[: m.start()].strip()
    return body, upper, lower


def _extract_latex_frac_fit(text: str) -> tuple[str, str]:
    """剥离 \\frac{上}{下} 配合叠写，返回 (剩余主体, fit_code)。"""
    m = RE_LATEX_FRAC_FIT.search(text)
    if not m:
        return text, ""
    upper = (m.group(1) or "").strip()
    lower = (m.group(2) or "").strip()
    fit = f"{upper}/{lower}" if upper and lower else (upper or lower)
    body = (text[: m.start()] + text[m.end() :]).strip()
    return body, fit


def _parse_tolerance_body(body: str) -> tuple[str, str, str]:
    """从已剥离偏差/分数配合后的主体解析 prefix、base_value、fit_code。"""
    s = normalize_text(body)
    if not s:
        return "", "", ""

    compact = s.replace(" ", "")
    fit_m = RE_FIT_TOLERANCE.match(compact)
    if fit_m:
        return (
            (fit_m.group("prefix") or "").strip(),
            (fit_m.group("base") or "").strip(),
            (fit_m.group("fit") or "").replace(" ", ""),
        )

    paren_fit = RE_PAREN_FIT_TOLERANCE.match(s)
    if paren_fit:
        return (
            (paren_fit.group("prefix") or "").strip(),
            (paren_fit.group("base") or "").strip(),
            (paren_fit.group("fit") or "").replace(" ", ""),
        )

    tail = RE_TOLERANCE_BODY_TAIL.match(s)
    if tail:
        return (
            (tail.group("prefix") or "").strip(),
            (tail.group("base") or "").strip(),
            (tail.group("fit") or "").strip(),
        )

    return "", "", ""


def parse_tolerance_from_raw_text(text: str) -> ParsedToleranceFields:
    """
    从尺寸公差 raw_text（OCR 或 VLM LaTeX 约定）解析结构化字段。

    支持形态
    --------
    - 对称：``26±0.1``、``321(±0.01)``
    - 非对称 LaTeX：``5^{+0.1}_{0}``、``Φ300f7(^{-0.056}_{-0.108})``
    - 配合：``Φ50H7``、``321(H7/g6)``、``Φ100\\frac{H3}{k4}``
    """
    s = normalize_text(text)
    if not s:
        return ParsedToleranceFields()

    sym = RE_SYMMETRIC_TOLERANCE.search(s)
    if sym:
        tol_f = to_float(sym.group("tol"))
        upper_s = format_deviation_from_float(tol_f) if tol_f is not None else ""
        lower_s = (
            format_deviation_from_float(-tol_f) if tol_f is not None else ""
        )
        fit_code = ""
        rest = s[sym.end() :].strip().replace(" ", "")
        if rest and re.match(
            r"^[A-Za-z]{1,3}\d{1,2}(?:/[A-Za-z]{1,3}\d{1,2})?$",
            rest,
        ):
            fit_code = rest
        return ParsedToleranceFields(
            prefix=(sym.group("prefix") or "").strip(),
            base_value=(sym.group("base") or "").strip(),
            fit_code=fit_code,
            upper_val=upper_s,
            lower_val=lower_s,
        )

    paren_sym = RE_PAREN_SYMMETRIC_TOLERANCE.match(s)
    if paren_sym:
        tol_f = to_float(paren_sym.group("tol"))
        upper_s = format_deviation_from_float(tol_f) if tol_f is not None else ""
        lower_s = (
            format_deviation_from_float(-tol_f) if tol_f is not None else ""
        )
        return ParsedToleranceFields(
            prefix=(paren_sym.group("prefix") or "").strip(),
            base_value=(paren_sym.group("base") or "").strip(),
            fit_code="",
            upper_val=upper_s,
            lower_val=lower_s,
        )

    body, upper, lower = _extract_latex_deviation_suffix(s)
    body, frac_fit = _extract_latex_frac_fit(body)
    prefix, base, inline_fit = _parse_tolerance_body(body)
    fit_code = frac_fit or inline_fit

    return ParsedToleranceFields(
        prefix=prefix,
        base_value=base,
        fit_code=fit_code,
        upper_val=upper,
        lower_val=lower,
    )


def to_float(value: Any) -> Optional[float]:
    """
    将字符串或数值转为 float；失败返回 None。

    Parameters
    ----------
    value :
        待转换的值。

    Returns
    -------
    float | None
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        m = RE_NUMBER.search(s)
        if m:
            try:
                return float(m.group(0))
            except ValueError:
                return None
    return None


def match_float(text: str, pattern: re.Pattern[str]) -> Optional[float]:
    """
    用正则从文本中提取第一个 capture group 并转为 float。

    Parameters
    ----------
    text :
        待匹配原文。
    pattern :
        含至少一个捕获组的已编译正则。

    Returns
    -------
    float | None
    """
    m = pattern.search(normalize_text(text))
    if not m:
        return None
    return to_float(m.group(1))


def parse_angle_degrees(text: str) -> Optional[float]:
    """
    解析角度为十进制度。

    支持 ``30°``、``2-30°``、``2处30°``、``28°46′``、``28°46′30″`` 等；
    分/秒换算为 ``度 + 分/60 + 秒/3600``。
    """
    m = RE_ANGLE.search(normalize_text(text) or text or "")
    if not m:
        return None
    deg = to_float(m.group("deg"))
    if deg is None:
        return None
    minute = to_float(m.group("minute") or "") or 0.0
    second = to_float(m.group("second") or "") or 0.0
    return deg + minute / 60.0 + second / 3600.0


def extract_taper_value(text: str) -> Optional[float]:
    """
    从 OCR / raw_text 提取锥度比值（分子/分母）。

    兼容旧调用；完整字段见 ``parse_taper_spec``。
    """
    return parse_taper_spec(text).ratio_value


def extract_slope_value(text: str) -> Optional[float]:
    """
    从 OCR / raw_text 提取斜度比值（分子/分母）。

    兼容旧调用；完整字段见 ``parse_slope_spec``。
    """
    return parse_slope_spec(text).ratio_value


@dataclass
class RatioAnnotationSpec:
    """锥度/斜度比例标注解析结果。"""

    ratio_numerator: Optional[float] = None
    ratio_denominator: Optional[float] = None
    ratio_value: Optional[float] = None
    direction: str = ""


def extract_ratio_direction(text: str) -> str:
    """从原文提取锥度/斜度标注方向（箭头或方位词）。"""
    t = normalize_text(text or "")
    if not t:
        return ""
    for marker, label in _RATIO_DIRECTION_MARKERS:
        if marker in t:
            return label
    return ""


def normalize_ratio_direction(raw: str) -> str:
    """规范锥度/斜度方向为 左/右/上/下等；无法识别时返回空串。"""
    s = normalize_text(raw or "").strip()
    if not s:
        return ""
    for marker, label in _RATIO_DIRECTION_MARKERS:
        if s == marker or s == label:
            return label
    return s


def parse_ratio_string(text: str, *, direction: str = "") -> RatioAnnotationSpec:
    """
    解析比例字符串（VLM ``ratio`` / ``raw_text`` 常用形态）。

    ``1:10`` → 分子 1、分母 10；单数字 ``5`` 视为 ``1:5``。
    """
    t = normalize_text(text or "").strip()
    out = RatioAnnotationSpec(direction=direction or extract_ratio_direction(t))
    if not t:
        return out

    m = RE_RATIO_PAIR.search(t)
    if m:
        out.ratio_numerator = to_float(m.group(1))
        out.ratio_denominator = to_float(m.group(2))
        return _finalize_ratio_spec(out)

    m = RE_RATIO_SINGLE.match(t)
    if m:
        out.ratio_denominator = to_float(m.group(1))
        return _finalize_ratio_spec(out)

    return out


def parse_ratio_annotation_from_vlm(raw_json: Mapping[str, Any]) -> RatioAnnotationSpec:
    """从 VLM JSON（``ratio`` / ``raw_text`` / ``direction``）解析比例标注。"""
    ratio_text = vlm_field(raw_json, "ratio") or vlm_field(raw_json, "raw_text") or ""
    direction = normalize_ratio_direction(vlm_field(raw_json, "direction") or "")
    return parse_ratio_string(ratio_text, direction=direction)


def _finalize_ratio_spec(spec: RatioAnnotationSpec) -> RatioAnnotationSpec:
    if spec.ratio_denominator is not None and spec.ratio_numerator is None:
        spec.ratio_numerator = 1.0
    if (
        spec.ratio_numerator is not None
        and spec.ratio_denominator is not None
        and spec.ratio_denominator != 0
    ):
        spec.ratio_value = spec.ratio_numerator / spec.ratio_denominator
    return spec


def parse_taper_spec(text: str) -> RatioAnnotationSpec:
    """
    解析锥度标注（GB/T 锥度比例写法）。

    ``△1:5``、``锥度 1:10``、``C1:5`` → 分子 1、分母 5/10、比值 0.2/0.1；
    ``△5`` 等单值写法视为 ``1:5``。
    """
    t = normalize_text(text or "")
    out = RatioAnnotationSpec(direction=extract_ratio_direction(t))
    if not t:
        return out

    m = RE_TAPER.search(t)
    if m:
        if m.group(1) is not None:
            out.ratio_numerator = to_float(m.group(1))
            out.ratio_denominator = to_float(m.group(2))
        else:
            out.ratio_denominator = to_float(m.group(2))
        return _finalize_ratio_spec(out)

    m = RE_TAPER_C_RATIO.search(t)
    if m:
        out.ratio_numerator = to_float(m.group(1))
        out.ratio_denominator = to_float(m.group(2))
        return _finalize_ratio_spec(out)

    return out


def parse_slope_spec(text: str) -> RatioAnnotationSpec:
    """
    解析斜度标注。

    ``∠1:10``、``斜度 1:6`` → 分子 1、分母 10/6、比值 0.1/0.166…；
    单值写法视为 ``1:N``。
    """
    t = normalize_text(text or "")
    out = RatioAnnotationSpec(direction=extract_ratio_direction(t))
    if not t:
        return out

    m = RE_SLOPE.search(t)
    if m:
        if m.group(1) is not None:
            out.ratio_numerator = to_float(m.group(1))
            out.ratio_denominator = to_float(m.group(2))
        else:
            out.ratio_denominator = to_float(m.group(2))
        return _finalize_ratio_spec(out)

    return out


def has_eqs_marker(text: str) -> bool:
    """文本是否含均布标记（``EQS`` 或「均布」）。"""
    return bool(RE_EQS_MARKER.search(normalize_text(text or "")))


def extract_eqs_value(text: str) -> Optional[float]:
    """提取与 EQS/均布 同行的间距或相关尺寸数值；未标注时返回 None。"""
    m = RE_EQS_VALUE.search(normalize_text(text or ""))
    if not m:
        return None
    return to_float(m.group(1))


# VLM output_schema（default.yaml）中 type="dimension" 表示 **尺寸公差**（YOLO 类「尺寸公差」），
# 含 prefix / base_value / fit_code / upper_val / lower_val，不是泛指「普通尺寸标注」。
VLM_TYPE_TOLERANCE = "dimension"
VLM_TYPE_GDT = "gdt"
VLM_TYPE_HOLE = "hole"
VLM_TYPE_ROUGHNESS = "roughness"
VLM_TYPE_SECTION_VIEW = "section_view"
VLM_TYPE_DETAIL_VIEW = "detail_view"
VLM_TYPE_DATUM = "datum"
VLM_TYPE_WELD_SYMBOL = "weld_symbol"
VLM_TYPE_TAPER = "taper"
VLM_TYPE_SLOPE = "slope"

# 表面粗糙度 OCR：Ra 1.6、Ra1.6
RE_ROUGHNESS_RA = re.compile(r"Ra\s*(\d+\.?\d*)", re.IGNORECASE)
RE_ROUGHNESS_RZ = re.compile(r"Rz\s*(\d+\.?\d*)", re.IGNORECASE)
# 螺纹 OCR：M8、M8×1-6g、4×M3、12 xM5、Rc1/8
RE_THREAD_NOMINAL = re.compile(
    r"(?:"
    r"\d+\s*[xX×]\s*M\s*(\d+)"
    r"|"
    r"(?:^|[^A-Za-z])M\s*(\d+)"
    r")",
    re.IGNORECASE,
)
RE_THREAD_PIPE = re.compile(r"R[cCpP]\s*(\d+)", re.IGNORECASE)
RE_THREAD_SERIES = re.compile(r"(?:^|[^A-Za-z])(Rc|Rp)(?=\s|\d|/)", re.IGNORECASE)
RE_THREAD_PITCH = re.compile(
    r"(?:^|[^A-Za-z])M\s*\d+(?:\.\d+)?\s*[×xX]\s*(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
RE_THREAD_TOLERANCE = re.compile(
    r"(?:^|[^A-Za-z])M\s*\d+(?:\.\d+)?"
    r"(?:\s*[×xX]\s*\d+(?:\.\d+)?)?"
    r"\s*[-−]\s*(\d?[A-Za-z]{1,2})\b",
    re.IGNORECASE,
)


def is_vlm_tolerance(raw_json: Optional[Mapping[str, Any]]) -> bool:
    """
    判断 ``raw_json`` 是否为尺寸公差类 VLM 结果。

    Parameters
    ----------
    raw_json :
        VLM 结构化 JSON。

    Returns
    -------
    bool
        ``type`` 为 ``dimension``（即尺寸公差 schema）时返回 True。
    """
    return vlm_type(raw_json) == VLM_TYPE_TOLERANCE


def is_vlm_gdt(raw_json: Optional[Mapping[str, Any]]) -> bool:
    """
    判断 ``raw_json`` 是否为形位公差类 VLM 结果。

    Parameters
    ----------
    raw_json :
        VLM 结构化 JSON。

    Returns
    -------
    bool
        ``type`` 为 ``gdt`` 时返回 True。
    """
    return vlm_type(raw_json) == VLM_TYPE_GDT


def is_vlm_hole(raw_json: Optional[Mapping[str, Any]]) -> bool:
    """判断 ``raw_json`` 是否为孔标注类 VLM 结果（``type=hole``）。"""
    return vlm_type(raw_json) == VLM_TYPE_HOLE


def is_vlm_roughness(raw_json: Optional[Mapping[str, Any]]) -> bool:
    """判断 ``raw_json`` 是否为表面粗糙度类 VLM 结果（``type=roughness``）。"""
    return vlm_type(raw_json) == VLM_TYPE_ROUGHNESS


def is_vlm_section_view(raw_json: Optional[Mapping[str, Any]]) -> bool:
    """判断 ``raw_json`` 是否为剖视图名称类 VLM 结果（``type=section_view``）。"""
    return vlm_type(raw_json) == VLM_TYPE_SECTION_VIEW


def is_vlm_detail_view(raw_json: Optional[Mapping[str, Any]]) -> bool:
    """判断 ``raw_json`` 是否为放大图名称类 VLM 结果（``type=detail_view``）。"""
    return vlm_type(raw_json) == VLM_TYPE_DETAIL_VIEW


def is_vlm_datum(raw_json: Optional[Mapping[str, Any]]) -> bool:
    """判断 ``raw_json`` 是否为基准符号类 VLM 结果（``type=datum``）。"""
    return vlm_type(raw_json) == VLM_TYPE_DATUM


def is_vlm_weld_symbol(raw_json: Optional[Mapping[str, Any]]) -> bool:
    """判断 ``raw_json`` 是否为焊缝符号类 VLM 结果（``type=weld_symbol``）。"""
    return vlm_type(raw_json) == VLM_TYPE_WELD_SYMBOL


def is_vlm_taper(raw_json: Optional[Mapping[str, Any]]) -> bool:
    """判断 ``raw_json`` 是否为锥度类 VLM 结果（``type=taper``）。"""
    return vlm_type(raw_json) == VLM_TYPE_TAPER


def is_vlm_slope(raw_json: Optional[Mapping[str, Any]]) -> bool:
    """判断 ``raw_json`` 是否为斜度类 VLM 结果（``type=slope``）。"""
    return vlm_type(raw_json) == VLM_TYPE_SLOPE


def parse_roughness_numeric(raw: Any) -> Optional[float]:
    """
    解析粗糙度数值字符串。

    支持 ``3.2``、``0.050``；双值写法 ``0.1/0.015`` 取斜杠前主值。
    """
    s = str(raw or "").strip()
    if not s:
        return None
    if "/" in s:
        s = s.split("/", 1)[0].strip()
    return to_float(s)


def extract_thread_nominal(text: str) -> Optional[int]:
    """
    提取螺纹公称尺寸整数部分。

    公制 ``M8``、``M12×1.25`` → 8 / 12；管螺纹 ``Rc1/8`` → 1。
    """
    t = normalize_text(text)
    m = RE_THREAD_NOMINAL.search(t)
    if m:
        return int(m.group(1) or m.group(2))
    m = RE_THREAD_PIPE.search(t)
    if m:
        return int(m.group(1))
    return None


def extract_thread_series(text: str) -> str:
    """提取螺纹系列：``M``、``Rc``、``Rp``；无法识别时返回空串。"""
    t = normalize_text(text)
    m = RE_THREAD_SERIES.search(t)
    if m:
        raw = m.group(1)
        return raw[0].upper() + raw[1:].lower()
    if RE_THREAD_NOMINAL.search(t):
        return "M"
    return ""


def extract_thread_pitch(text: str) -> Optional[float]:
    """提取细牙节距，如 ``M8×1`` → 1.0；粗牙或未标注时返回 None。"""
    t = normalize_text(text)
    m = RE_THREAD_PITCH.search(t)
    if not m:
        return None
    return to_float(m.group(1))


def extract_thread_tolerance(text: str) -> str:
    """提取螺纹公差带，如 ``M8×1-6g`` → ``6g``、``M5-6H`` → ``6H``。"""
    t = normalize_text(text)
    m = RE_THREAD_TOLERANCE.search(t)
    if not m:
        return ""
    return m.group(1).strip()


def thread_spec_text_candidates(text: str) -> list[str]:
    """从多行原文中筛出含螺纹规格的候选行。"""
    raw = (text or "").strip()
    if not raw:
        return []
    lines = [normalize_text(ln) for ln in raw.splitlines() if ln.strip()]
    hits = [ln for ln in lines if extract_thread_nominal(ln) is not None]
    if hits:
        return hits
    return [normalize_text(raw)]


# 剖视图 / 放大图名称
RE_VIEW_SCALE = re.compile(
    r"(?:比例\s*)?(\d+(?:\.\d+)?)\s*[:：]\s*(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
RE_VIEW_SCALE_OCR_TYPO = re.compile(
    r"[Mm](\d+(?:\.\d+)?)\s*[:：]\s*(\d+(?:\.\d+)?)",
)
RE_SECTION_VIEW_HYPHEN = re.compile(r"^([A-Za-z])\s*[-－—]+\s*([A-Za-z])$")
RE_SECTION_VIEW_SPACE = re.compile(r"^([A-Za-z])\s+([A-Za-z])$")
RE_SECTION_VIEW_DOUBLE = re.compile(r"^([A-Za-z])\1$")
RE_SECTION_VIEW_INLINE = re.compile(
    r"(?:剖面|断面|SECTION)\s*([A-Za-z])\s*[-－—]+\s*([A-Za-z])",
    re.IGNORECASE,
)
RE_SECTION_VIEW_INLINE_PAIR = re.compile(
    r"(?:剖面|断面|SECTION)\s*([A-Za-z])\s*([A-Za-z])\b",
    re.IGNORECASE,
)
RE_DETAIL_ROMAN = re.compile(r"^(I|II|III|IV|V|VI|VII|VIII|IX|X)$", re.IGNORECASE)
RE_DETAIL_LETTER = re.compile(r"^[A-Z]$")
RE_DETAIL_LOCAL = re.compile(r"(?:局部|放大)(?:图)?\s*([A-Za-zIVX]+)", re.IGNORECASE)


def normalize_view_name_hyphen(name: str) -> str:
    """将 ``A--A``、``a-a`` 规范为 ``A-A``。"""
    s = normalize_text(name or "")
    s = re.sub(r"\s*[-－—]+\s*", "-", s)
    m = re.match(r"^([A-Za-z])-([A-Za-z])$", s)
    if m:
        return f"{m.group(1).upper()}-{m.group(2).upper()}"
    return s.upper() if re.fullmatch(r"[A-Za-zIVX]+", s) else s


def normalize_view_scale(scale: str) -> str:
    """规范比例字符串；非 ``数字:数字`` 形态返回空串。"""
    s = normalize_text(scale or "")
    if not s:
        return ""
    m = RE_VIEW_SCALE.search(s)
    if not m:
        m = RE_VIEW_SCALE_OCR_TYPO.search(s)
    if not m:
        return ""
    left = m.group(1).rstrip("0").rstrip(".") if "." in m.group(1) else m.group(1)
    right = m.group(2).rstrip("0").rstrip(".") if "." in m.group(2) else m.group(2)
    return f"{left}:{right}"


def extract_view_scale(text: str) -> str:
    """从原文或比例字段中提取视图比例（如 ``1:2``）。"""
    return normalize_view_scale(text or "")


def parse_section_view_name(text: str) -> str:
    """
    从 OCR / raw_text 解析剖视图名称。

    支持 ``A-A``、``A-A剖面``、``剖面 A-A``、``SECTION B-B``、``AA``、``AB`` 等。
    """
    candidates = [normalize_text(ln) for ln in (text or "").splitlines() if ln.strip()]
    if not candidates:
        candidates = [normalize_text(text or "")]

    for line in candidates:
        if not line or line.startswith("比例") or RE_VIEW_SCALE.search(line):
            continue
        if RE_DETAIL_ROMAN.fullmatch(line):
            continue

        m = RE_SECTION_VIEW_INLINE.search(line)
        if m:
            return f"{m.group(1).upper()}-{m.group(2).upper()}"

        m = RE_SECTION_VIEW_INLINE_PAIR.search(line)
        if m:
            return f"{m.group(1).upper()}-{m.group(2).upper()}"

        cleaned = re.sub(r"剖面|断面", "", line, flags=re.IGNORECASE).strip()
        cleaned = re.sub(r"^SECTION\s+", "", cleaned, flags=re.IGNORECASE).strip()
        cleaned = re.sub(r"剖面$", "", cleaned, flags=re.IGNORECASE).strip()
        if not cleaned or re.search(r"\d", cleaned):
            continue

        m = RE_SECTION_VIEW_HYPHEN.match(cleaned)
        if m:
            return f"{m.group(1).upper()}-{m.group(2).upper()}"

        m = RE_SECTION_VIEW_SPACE.match(cleaned)
        if m:
            return f"{m.group(1).upper()}-{m.group(2).upper()}"

        m = RE_SECTION_VIEW_DOUBLE.match(cleaned)
        if m:
            return f"{m.group(1).upper()}-{m.group(1).upper()}"

    return ""


def parse_detail_view_name(text: str) -> str:
    """
    从 OCR / raw_text 解析放大图 / 局部视图名称。

    支持罗马数字 ``I``/``IV``、单字母 ``F``、``局部A``、``放大图 B`` 等。
    """
    candidates = [normalize_text(ln) for ln in (text or "").splitlines() if ln.strip()]
    if not candidates:
        candidates = [normalize_text(text or "")]

    for line in candidates:
        if not line or line.startswith("比例") or RE_VIEW_SCALE.search(line):
            continue

        m = RE_DETAIL_LOCAL.search(line)
        if m:
            token = m.group(1).strip()
            if RE_DETAIL_ROMAN.fullmatch(token):
                return token.upper()
            if len(token) == 1 and token.isalpha():
                return token.upper()
            return token.upper()

        cleaned = re.sub(r"图$", "", line).strip()
        if RE_DETAIL_ROMAN.fullmatch(cleaned):
            return cleaned.upper()
        if RE_DETAIL_LETTER.fullmatch(cleaned):
            return cleaned.upper()

    return ""


DATUM_DIRECTIONS = frozenset({"上", "下", "左", "右", "倾斜"})
_DATUM_DIRECTION_ALIASES = {
    "上": "上",
    "下": "下",
    "左": "左",
    "右": "右",
    "倾斜": "倾斜",
    "up": "上",
    "down": "下",
    "left": "左",
    "right": "右",
    "tilt": "倾斜",
    "oblique": "倾斜",
}
RE_DATUM_LETTER = re.compile(r"^[A-Z]$")


def normalize_datum_direction(raw: str) -> str:
    """规范基准三角形指引方向为 上/下/左/右/倾斜；无法识别时返回空串。"""
    s = normalize_text(raw or "").strip()
    if not s:
        return ""
    key = s.lower() if s.isascii() else s
    return _DATUM_DIRECTION_ALIASES.get(key, s if s in DATUM_DIRECTIONS else "")


def parse_datum_letter(text: str) -> str:
    """从 OCR / raw_text 提取基准字母（单个大写字母）。"""
    t = normalize_text(text or "").strip()
    if not t:
        return ""
    if RE_DATUM_LETTER.fullmatch(t):
        return t
    m = re.search(r"(?:^|[^A-Za-z])([A-Z])(?:[^A-Za-z]|$)", t)
    if m:
        return m.group(1)
    return ""


# 焊缝符号（GB/T 324 组成部分）
WELD_REFERENCE_LINE_SOLID_AND_DASHED = "solid_and_dashed"
WELD_REFERENCE_LINE_SOLID_ONLY = "solid_only"

WELD_BASIC_SYMBOLS = {
    "fillet_weld",
    "spot_weld",
    "seam_weld",
    "v_groove_weld",
    "bevel_groove_weld",
    "u_groove_weld",
    "j_groove_weld",
    "square_groove_weld",
    "plug_weld",
    "slot_weld",
    "surfacing_weld",
    "flange_weld",
    "backing_weld",
}
WELD_AUXILIARY_SYMBOLS = {
    "convex_face",
    "concave_face",
    "flat_face",
    "flush_face",
}
WELD_SUPPLEMENTARY_SYMBOLS = {
    "field_weld",
    "all_around",
    "peripheral_weld",
    "tail_weld",
    "melt_through",
    "consumable_insert",
}
WELD_DIMENSION_POSITIONS = {"above", "below", "left", "right"}
WELD_DIMENSION_TYPES = {
    "leg_size",
    "weld_length",
    "pitch",
    "count",
    "groove_depth",
    "root_gap",
    "throat_thickness",
    "other",
}

_WELD_REFERENCE_LINE_ALIASES = {
    "solid_and_dashed": WELD_REFERENCE_LINE_SOLID_AND_DASHED,
    "solid_only": WELD_REFERENCE_LINE_SOLID_ONLY,
    "实线虚线": WELD_REFERENCE_LINE_SOLID_AND_DASHED,
    "实线+虚线": WELD_REFERENCE_LINE_SOLID_AND_DASHED,
    "实线和虚线": WELD_REFERENCE_LINE_SOLID_AND_DASHED,
    "仅实线": WELD_REFERENCE_LINE_SOLID_ONLY,
    "只有实线": WELD_REFERENCE_LINE_SOLID_ONLY,
}
_WELD_BASIC_SYMBOL_ALIASES = {
    "fillet_weld": "fillet_weld",
    "spot_weld": "spot_weld",
    "seam_weld": "seam_weld",
    "v_groove_weld": "v_groove_weld",
    "bevel_groove_weld": "bevel_groove_weld",
    "u_groove_weld": "u_groove_weld",
    "j_groove_weld": "j_groove_weld",
    "square_groove_weld": "square_groove_weld",
    "plug_weld": "plug_weld",
    "slot_weld": "slot_weld",
    "surfacing_weld": "surfacing_weld",
    "flange_weld": "flange_weld",
    "backing_weld": "backing_weld",
    "角焊": "fillet_weld",
    "角焊缝": "fillet_weld",
    "点焊": "spot_weld",
    "点焊缝": "spot_weld",
    "缝焊": "seam_weld",
    "塞焊": "plug_weld",
    "槽焊": "slot_weld",
    "堆焊": "surfacing_weld",
}
_WELD_AUXILIARY_ALIASES = {
    "convex_face": "convex_face",
    "concave_face": "concave_face",
    "flat_face": "flat_face",
    "flush_face": "flush_face",
    "凸面": "convex_face",
    "凹面": "concave_face",
    "平面": "flat_face",
    "齐平": "flush_face",
}
_WELD_SUPPLEMENTARY_ALIASES = {
    "field_weld": "field_weld",
    "all_around": "all_around",
    "peripheral_weld": "peripheral_weld",
    "tail_weld": "tail_weld",
    "melt_through": "melt_through",
    "consumable_insert": "consumable_insert",
    "现场焊": "field_weld",
    "周围焊": "all_around",
    "周围焊缝": "all_around",
    "周边焊": "peripheral_weld",
    "熔透": "melt_through",
}
_WELD_DIM_TYPE_ALIASES = {
    "leg_size": "leg_size",
    "weld_length": "weld_length",
    "pitch": "pitch",
    "count": "count",
    "groove_depth": "groove_depth",
    "root_gap": "root_gap",
    "throat_thickness": "throat_thickness",
    "other": "other",
    "焊脚": "leg_size",
    "焊脚尺寸": "leg_size",
    "焊缝长度": "weld_length",
    "间距": "pitch",
    "数量": "count",
    "坡口深度": "groove_depth",
    "根部间隙": "root_gap",
    "喉厚": "throat_thickness",
}
RE_WELD_TYPE_FILLET = re.compile(r"角焊(?:缝)?", re.IGNORECASE)
RE_WELD_TYPE_SPOT = re.compile(r"点焊(?:缝)?", re.IGNORECASE)
RE_WELD_TYPE_SEAM = re.compile(r"缝焊(?:缝)?", re.IGNORECASE)
RE_NUMBERS_IN_TEXT = re.compile(r"\d+(?:\.\d+)?")


@dataclass
class WeldSymbolSpec:
    """焊缝符号解析结果。"""

    reference_line_type: str = ""
    basic_symbol_above: str = ""
    basic_symbol_below: str = ""
    auxiliary_symbol_above: str = ""
    auxiliary_symbol_below: str = ""
    supplementary_symbol_head: str = ""
    supplementary_symbol_tail: str = ""
    weld_dimensions: List[Dict[str, Any]] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.weld_dimensions is None:
            self.weld_dimensions = []


def normalize_weld_enum(raw: str, aliases: Mapping[str, str], allowed: set[str]) -> str:
    """将 VLM/OCR 原文规范为焊缝相关枚举值。"""
    s = normalize_text(raw or "").strip()
    if not s:
        return ""
    key = s.lower() if s.isascii() else s
    val = aliases.get(key, aliases.get(s, s))
    return val if val in allowed else ""


def normalize_weld_reference_line(raw: str) -> str:
    return normalize_weld_enum(
        raw,
        _WELD_REFERENCE_LINE_ALIASES,
        {WELD_REFERENCE_LINE_SOLID_AND_DASHED, WELD_REFERENCE_LINE_SOLID_ONLY},
    )


def normalize_weld_basic_symbol(raw: str) -> str:
    return normalize_weld_enum(raw, _WELD_BASIC_SYMBOL_ALIASES, WELD_BASIC_SYMBOLS)


def normalize_weld_auxiliary_symbol(raw: str) -> str:
    return normalize_weld_enum(raw, _WELD_AUXILIARY_ALIASES, WELD_AUXILIARY_SYMBOLS)


def normalize_weld_supplementary_symbol(raw: str) -> str:
    return normalize_weld_enum(raw, _WELD_SUPPLEMENTARY_ALIASES, WELD_SUPPLEMENTARY_SYMBOLS)


def normalize_weld_dimension_position(raw: str) -> str:
    s = normalize_text(raw or "").strip().lower()
    mapping = {
        "above": "above",
        "below": "below",
        "left": "left",
        "right": "right",
        "上": "above",
        "下": "below",
        "左": "left",
        "右": "right",
        "上方": "above",
        "下方": "below",
        "左侧": "left",
        "右侧": "right",
    }
    return mapping.get(s, s if s in WELD_DIMENSION_POSITIONS else "")


def normalize_weld_dimension_type(raw: str) -> str:
    return normalize_weld_enum(raw, _WELD_DIM_TYPE_ALIASES, WELD_DIMENSION_TYPES)


def parse_weld_dimensions(raw: Any) -> List[Dict[str, Any]]:
    """解析 VLM weld_dimensions 数组。"""
    if not isinstance(raw, list):
        return []
    out: List[Dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        position = normalize_weld_dimension_position(str(item.get("position") or ""))
        dim_type = normalize_weld_dimension_type(str(item.get("dim_type") or ""))
        raw_text = str(item.get("raw_text") or item.get("value") or "").strip()
        value = to_float(item.get("value"))
        if value is None and raw_text:
            value = to_float(raw_text)
        if not position and not dim_type and value is None and not raw_text:
            continue
        out.append(
            {
                "position": position,
                "dim_type": dim_type,
                "value": value,
                "raw_text": raw_text,
            }
        )
    return out


def parse_weld_symbol_from_vlm(raw_json: Mapping[str, Any]) -> WeldSymbolSpec:
    """从 VLM JSON 读取焊缝符号各组成部分。"""
    spec = WeldSymbolSpec(
        reference_line_type=normalize_weld_reference_line(
            str(raw_json.get("reference_line_type") or "")
        ),
        basic_symbol_above=normalize_weld_basic_symbol(
            str(raw_json.get("basic_symbol_above") or "")
        ),
        basic_symbol_below=normalize_weld_basic_symbol(
            str(raw_json.get("basic_symbol_below") or "")
        ),
        auxiliary_symbol_above=normalize_weld_auxiliary_symbol(
            str(raw_json.get("auxiliary_symbol_above") or "")
        ),
        auxiliary_symbol_below=normalize_weld_auxiliary_symbol(
            str(raw_json.get("auxiliary_symbol_below") or "")
        ),
        supplementary_symbol_head=normalize_weld_supplementary_symbol(
            str(raw_json.get("supplementary_symbol_head") or "")
        ),
        supplementary_symbol_tail=normalize_weld_supplementary_symbol(
            str(raw_json.get("supplementary_symbol_tail") or "")
        ),
        weld_dimensions=parse_weld_dimensions(raw_json.get("weld_dimensions")),
    )
    return spec


def apply_weld_symbol_spec(target: Any, spec: WeldSymbolSpec) -> None:
    """将 ``WeldSymbolSpec`` 写入模型实例。"""
    target.reference_line_type = spec.reference_line_type
    target.basic_symbol_above = spec.basic_symbol_above
    target.basic_symbol_below = spec.basic_symbol_below
    target.auxiliary_symbol_above = spec.auxiliary_symbol_above
    target.auxiliary_symbol_below = spec.auxiliary_symbol_below
    target.supplementary_symbol_head = spec.supplementary_symbol_head
    target.supplementary_symbol_tail = spec.supplementary_symbol_tail
    target.weld_dimensions = list(spec.weld_dimensions or [])
    _sync_weld_flat_dimensions(target)


def _sync_weld_flat_dimensions(target: Any) -> None:
    """由 ``weld_dimensions`` 同步各方位扁平尺寸字段。"""
    for pos in WELD_DIMENSION_POSITIONS:
        setattr(target, f"dim_{pos}_type", "")
        setattr(target, f"dim_{pos}_value", None)
    for item in target.weld_dimensions or []:
        pos = normalize_weld_dimension_position(str(item.get("position") or ""))
        if pos not in WELD_DIMENSION_POSITIONS:
            continue
        dim_type = normalize_weld_dimension_type(str(item.get("dim_type") or ""))
        value = item.get("value")
        if value is None:
            value = to_float(item.get("raw_text"))
        setattr(target, f"dim_{pos}_type", dim_type)
        setattr(target, f"dim_{pos}_value", value)


def validate_weld_symbol_structure(spec: WeldSymbolSpec) -> bool:
    """
    校验基准线与基本符号的布局约束。

    情况1（实线+虚线）→ 基本符号仅在一侧（上或下）；
    情况2（仅实线）→ 基本符号上下各一。
    """
    above = bool(spec.basic_symbol_above)
    below = bool(spec.basic_symbol_below)
    if not above and not below:
        return False
    rt = spec.reference_line_type
    if rt == WELD_REFERENCE_LINE_SOLID_AND_DASHED:
        return (above ^ below) or (above or below)
    if rt == WELD_REFERENCE_LINE_SOLID_ONLY:
        return above and below
    return above or below


def parse_weld_basic_symbol_from_text(text: str) -> str:
    """从 OCR 原文识别基本符号类型。"""
    t = normalize_text(text or "")
    if RE_WELD_TYPE_SPOT.search(t):
        return "spot_weld"
    if RE_WELD_TYPE_SEAM.search(t):
        return "seam_weld"
    if RE_WELD_TYPE_FILLET.search(t):
        return "fillet_weld"
    return ""


def parse_weld_numbers_as_dimensions(text: str) -> List[Dict[str, Any]]:
    """
    将原文中的数字转为尺寸项。

    仅一个数字时默认 dim_type=leg_size、position=above；
    多个数字时不臆测位置，dim_type 留空。
    """
    nums = [to_float(m.group(0)) for m in RE_NUMBERS_IN_TEXT.finditer(normalize_text(text or ""))]
    nums = [n for n in nums if n is not None]
    if not nums:
        return []
    if len(nums) == 1:
        return [
            {
                "position": "above",
                "dim_type": "leg_size",
                "value": nums[0],
                "raw_text": str(nums[0]),
            }
        ]
    return [
        {
            "position": "",
            "dim_type": "",
            "value": n,
            "raw_text": str(n),
        }
        for n in nums
    ]


def infer_weld_symbol_from_text(
    raw_text: str,
    summary: str,
    base: Optional[WeldSymbolSpec] = None,
) -> WeldSymbolSpec:
    """从 raw_text / summary 补全焊缝字段（兼容旧版 VLM 输出）。"""
    spec = base or WeldSymbolSpec()
    combined = normalize_text(f"{raw_text or ''}\n{summary or ''}")

    if not spec.reference_line_type:
        if any(k in combined for k in ("虚线", "点划线", "dash")):
            spec.reference_line_type = WELD_REFERENCE_LINE_SOLID_AND_DASHED
        elif any(k in combined for k in ("实线", "参考线", "基准线", "水平线")):
            if "虚线" not in combined and "点划" not in combined:
                spec.reference_line_type = WELD_REFERENCE_LINE_SOLID_ONLY

    basic = parse_weld_basic_symbol_from_text(raw_text) or parse_weld_basic_symbol_from_text(
        summary
    )
    if basic and not spec.basic_symbol_above and not spec.basic_symbol_below:
        if "下方" in combined or "线下" in combined or "参考线下方" in combined:
            spec.basic_symbol_below = basic
        else:
            spec.basic_symbol_above = basic

    if "三角形" in combined and not spec.basic_symbol_above and not spec.basic_symbol_below:
        if "下方" in combined or "参考线下方" in combined:
            spec.basic_symbol_below = "fillet_weld"
        elif "上方" in combined or "参考线上方" in combined:
            spec.basic_symbol_above = "fillet_weld"
        else:
            spec.basic_symbol_above = "fillet_weld"

    if "圆圈" in combined or "现场焊" in combined:
        if "左侧" in combined or "头部" in combined or "箭头" in combined:
            spec.supplementary_symbol_head = normalize_weld_supplementary_symbol("现场焊")
        else:
            spec.supplementary_symbol_tail = normalize_weld_supplementary_symbol("现场焊")
    if "周围" in combined:
        spec.supplementary_symbol_tail = normalize_weld_supplementary_symbol("周围焊")

    if not spec.weld_dimensions:
        spec.weld_dimensions = parse_weld_numbers_as_dimensions(raw_text)

    return spec


# 中心孔（GB/T 145 等标注形态）
_CENTER_HOLE_TYPE_MAP = {
    "A": "type_a",
    "B": "type_b",
    "R": "type_r",
    "C": "type_c",
}
RE_CENTER_HOLE_KEYWORD = re.compile(r"中心孔")
RE_CENTER_HOLE_TYPE_LABEL = re.compile(r"(?:中心孔\s*)?([ABCR])型", re.IGNORECASE)
RE_CENTER_HOLE_ABR = re.compile(
    r"(?:中心孔\s*)?([ABR])\s*(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
RE_CENTER_HOLE_C = re.compile(
    r"C\s*M?\s*(\d+)\s*L\s*(\d+)\s*/\s*(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
RE_CENTER_HOLE_C_COMPACT = re.compile(
    r"CM(\d+)L(\d+)/(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)


@dataclass
class CenterHoleSpec:
    """中心孔标注解析结果。"""

    center_hole_type: str = ""
    guide_hole_diameter_d: Optional[float] = None
    taper_end_face_diameter_d1: Optional[float] = None
    thread_designation: Optional[int] = None
    thread_length: Optional[int] = None
    taper_end_face_diameter: Optional[float] = None


def has_center_hole_marker(text: str) -> bool:
    """文本是否含中心孔标注标识。"""
    t = normalize_text(text or "")
    if not t:
        return False
    if RE_CENTER_HOLE_KEYWORD.search(t):
        return True
    if RE_CENTER_HOLE_TYPE_LABEL.search(t):
        return True
    if RE_CENTER_HOLE_ABR.search(t):
        return True
    if RE_CENTER_HOLE_C.search(t) or RE_CENTER_HOLE_C_COMPACT.search(t):
        return True
    return False


def parse_center_hole_spec(text: str) -> CenterHoleSpec:
    """
    解析中心孔标注（GB/T 145 常见写法）。

    A/B/R 型：``A2.5/5.7`` → 导向孔直径 D、锥形孔端面直径 D1；
    C 型：``CM10L30/16.3`` → 螺纹代号、螺纹长度、锥形孔端面直径。
    """
    t = normalize_text(text or "")
    out = CenterHoleSpec()
    if not t:
        return out

    m = RE_CENTER_HOLE_C_COMPACT.search(t) or RE_CENTER_HOLE_C.search(t)
    if m:
        out.center_hole_type = "type_c"
        out.thread_designation = int(m.group(1))
        out.thread_length = int(m.group(2))
        out.taper_end_face_diameter = to_float(m.group(3))
        return out

    m = RE_CENTER_HOLE_ABR.search(t)
    if m:
        letter = m.group(1).upper()
        out.center_hole_type = _CENTER_HOLE_TYPE_MAP.get(letter, "")
        out.guide_hole_diameter_d = to_float(m.group(2))
        out.taper_end_face_diameter_d1 = to_float(m.group(3))
        return out

    m = RE_CENTER_HOLE_TYPE_LABEL.search(t)
    if m:
        out.center_hole_type = _CENTER_HOLE_TYPE_MAP.get(m.group(1).upper(), "")
    return out


def split_gdt_raw_text(raw_text: str) -> list[str]:
    """将形位公差 ``raw_text`` 框格串按 ``|`` 拆成各格原文。"""
    if not raw_text:
        return []
    return [p.strip() for p in raw_text.split("|") if p.strip()]


def parse_gdt_tolerance_value(tolerance: str) -> tuple[Optional[float], bool]:
    """
    解析形位公差公差值字符串。

    Returns
    -------
    (数值, 是否带直径符号 Φ)
    """
    s = (tolerance or "").strip()
    if not s:
        return None, False
    has_phi = "Φ" in s or "φ" in s
    for old in ("Φ", "φ"):
        s = s.replace(old, "")
    s = s.strip()
    return to_float(s), has_phi


def vlm_type(raw_json: Optional[Mapping[str, Any]]) -> str:
    """读取 VLM JSON 的 ``type`` 字段，缺省为空串。"""
    if not raw_json:
        return ""
    return str(raw_json.get("type") or "").strip()


def vlm_field(raw_json: Optional[Mapping[str, Any]], key: str) -> Optional[str]:
    """
    读取 VLM JSON 中某字符串字段；空串视为 None。

    Parameters
    ----------
    raw_json :
        VLM 结构化结果。
    key :
        字段名，如 ``base_value``、``value``。

    Returns
    -------
    str | None
    """
    if not raw_json:
        return None
    val = raw_json.get(key)
    if val is None:
        return None
    s = str(val).strip()
    return s or None


def vlm_bool(raw_json: Optional[Mapping[str, Any]], key: str) -> Optional[bool]:
    """读取 VLM JSON 布尔字段。"""
    if not raw_json:
        return None
    val = raw_json.get(key)
    if isinstance(val, bool):
        return val
    if val is None:
        return None
    s = str(val).strip().lower()
    if s in ("true", "1", "yes"):
        return True
    if s in ("false", "0", "no"):
        return False
    return None


def parse_deviation(value: Any) -> Optional[float]:
    """
    解析偏差字符串（如 ``+0.05``、``-0.02``、``0``）为 float。

    Parameters
    ----------
    value :
        VLM 或 OCR 偏差原文。

    Returns
    -------
    float | None
    """
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return to_float(s)


def deviation_string(value: Any) -> str:
    """保留 VLM 偏差原文字符串（含正负号，不规范化小数位）。"""
    if value is None:
        return ""
    return str(value).strip()


def format_deviation_from_float(value: Optional[float]) -> str:
    """OCR 等路径由数值反推偏差字符串。"""
    if value is None:
        return ""
    s = str(value)
    if value > 0 and not s.startswith("+"):
        return f"+{s}"
    return s


_RE_FIT_LETTERS = re.compile(r"^([A-Za-z]{1,3})")


def fit_code_role(code: str) -> str:
    """
    判断单个公差带代号属于孔还是轴。

    ISO 惯例：代号字母全大写（含 JS）为孔，全小写为轴。
    """
    s = (code or "").strip()
    if not s:
        return ""
    m = _RE_FIT_LETTERS.match(s)
    if not m:
        return ""
    letters = m.group(1)
    if letters.isupper():
        return "hole"
    if letters.islower():
        return "shaft"
    return "hole" if letters[0].isupper() else "shaft"


def assign_hole_shaft_fit_codes(codes: list[str]) -> tuple[str, str]:
    """
    从配合代号列表派生孔/轴代号。

    双代号（如 H7/g6）按顺序：前者孔、后者轴。
    单代号按字母大小写归类。
    """
    cleaned = [c.strip() for c in codes if (c or "").strip()]
    if len(cleaned) >= 2:
        return cleaned[0], cleaned[1]
    if len(cleaned) == 1:
        role = fit_code_role(cleaned[0])
        if role == "hole":
            return cleaned[0], ""
        if role == "shaft":
            return "", cleaned[0]
    return "", ""


def hole_is_through_depth(depth: str) -> bool:
    """深度字段是否为「贯穿」类描述（无数值）。"""
    d = (depth or "").strip()
    if not d:
        return False
    return any(k in d for k in _HOLE_THROUGH_KEYWORDS) or d == "通"


def hole_parse_depth(depth: str) -> Optional[float]:
    """解析孔深度数值；贯穿类描述返回 None。"""
    if hole_is_through_depth(depth):
        return None
    s = (depth or "").strip()
    s = re.sub(r"^[↧↓⍒深]\s*", "", s)
    s = s.replace("↧", "").strip()
    if s in ("", "/"):
        return None
    return to_float(s)


def hole_depth_from_line(line_text: str) -> Optional[float]:
    """从 line_text 中的 ↧/↓ 后缀提取深度数值。"""
    s = normalize_text(line_text)
    m = re.search(r"[↧↓⍒]\s*(\d+\.?\d*)", s)
    return to_float(m.group(1)) if m else None


def hole_extract_diameter(text: str) -> Optional[float]:
    """从规格或 line_text 中提取 Φ 直径数值。"""
    m = RE_HOLE_DIAMETER.search(normalize_text(text))
    return to_float(m.group(1)) if m else None


def hole_is_thread_spec(text: str) -> bool:
    """是否为螺纹孔规格（M…、UNC 等）。"""
    t = normalize_text(text)
    if RE_HOLE_THREAD.search(t):
        return True
    return bool(re.search(r"UNC|UNF|-\s*\d+\s*[A-Za-z]", t))


def hole_extract_qty(text: str) -> Optional[int]:
    """从规格或原文前缀提取孔数量（如 ``2x Φ4``、``4-Φ6``）。"""
    s = normalize_text(text or "")
    if not s:
        return None
    m = RE_HOLE_QTY_PREFIX.match(s)
    if m:
        return int(m.group(1))
    return None


RE_HOLE_FIT_CODE = re.compile(r"\b([A-Z]\d{1,2})\b")
RE_HOLE_COUNTERBORE_CYL = re.compile(r"⌴\s*[Φ]?\s*(\d+\.?\d*)")
RE_HOLE_COUNTERBORE_CON = re.compile(r"⌵\s*[Φ]?\s*(\d+\.?\d*)")
RE_HOLE_COUNTERBORE_ANGLE = re.compile(r"[xX×]\s*(\d+\.?\d*)\s*°?")


def hole_extract_fit_code(text: str) -> str:
    """提取孔公差带代号（如 H7、H8），不含螺纹 ``-6H`` 形式。"""
    t = normalize_text(text)
    if extract_thread_tolerance(t):
        return ""
    m = RE_HOLE_FIT_CODE.search(t)
    return m.group(1) if m else ""


def hole_extract_counterbore_diameter_cylindrical(text: str) -> Optional[float]:
    """柱形沉孔 / 锪孔大端直径（⌴）。"""
    m = RE_HOLE_COUNTERBORE_CYL.search(normalize_text(text))
    return to_float(m.group(1)) if m else None


def hole_extract_counterbore_diameter_conical(text: str) -> Optional[float]:
    """锥形沉孔大端直径（⌵）。"""
    m = RE_HOLE_COUNTERBORE_CON.search(normalize_text(text))
    return to_float(m.group(1)) if m else None


def hole_extract_counterbore_angle(text: str) -> Optional[float]:
    """锥形沉孔角度（如 x 90°）。"""
    m = RE_HOLE_COUNTERBORE_ANGLE.search(normalize_text(text))
    return to_float(m.group(1)) if m else None
