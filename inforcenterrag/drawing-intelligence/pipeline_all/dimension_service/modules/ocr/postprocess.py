"""OCR 后处理：文本纠错、图元伪影过滤、同视角重叠/嵌套框去重。

职责：
- 对 PaddleOCR 推理输出的 texts / boxes / scores 做结构化清洗
- 按配置依次执行文本纠错 → 伪影黑名单 → 重叠去重 → 嵌套去重

在 pipeline 中的位置：
- 位于 ``engine.OcrEngine.run`` 中，接在滑动/双视角推理之后
- 上游：``OcrRawResult``（pipeline 合并后的原始框）
- 下游：业务模块消费带 ``filtered`` / ``filter_rule`` 标记的 row 字典

输入输出：
- 输入：平行列表 texts / boxes / scores + 后处理配置字典
- 输出：row 字典列表（含 text / box / score 及可选过滤标记）与 report 统计字典

各子模块 ``action_mode=drop`` 时该步被抑制条目不再进入后续步骤；
``action_mode=tag`` 时保留条目并写入 ``filtered`` / ``filter_rule``。
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional, Set, Tuple

Box = Tuple[float, float, float, float]

_FILTER_RULE_TAGS = {
    "blacklist": "伪影",
    "overlap": "重叠",
    "nested": "嵌套",
}


# ---------- 文本归一化 & 伪影黑名单 ----------
def normalize_ocr_text(
    text: str,
    *,
    strip: bool = True,
    fullwidth_to_halfwidth: bool = True,
) -> str:
    """OCR 文本归一化：去首尾空白、全角 ASCII 转半角。

    Args:
        text: 原始识别文本。
        strip: 是否去除首尾空白。
        fullwidth_to_halfwidth: 是否将全角 ASCII 及全角空格转为半角。

    Returns:
        归一化后的文本字符串。
    """
    s = text or ""
    if strip:
        s = s.strip()
    if fullwidth_to_halfwidth:
        s = _fullwidth_ascii_to_halfwidth(s)
    return s


def _fullwidth_ascii_to_halfwidth(s: str) -> str:
    """将全角 ASCII（U+FF01~U+FF5E）及全角空格（U+3000）转为半角。"""
    out: List[str] = []
    for ch in s:
        code = ord(ch)
        if 0xFF01 <= code <= 0xFF5E:
            out.append(chr(code - 0xFEE0))
        elif code == 0x3000:
            out.append(" ")
        else:
            out.append(ch)
    return "".join(out)


def classify_artifact(text: str, cfg: Dict[str, Any]) -> Optional[str]:
    """判断文本是否命中伪影黑名单。

    Args:
        text: 待检测文本。
        cfg: 后处理配置字典（含 artifact_filter 子段）。

    Returns:
        命中黑名单返回 ``"blacklist"``，否则 ``None``。
    """
    if not cfg.get("enabled", False):
        return None
    artifact = cfg.get("artifact_filter") or {}
    if not artifact.get("enabled", False):
        return None

    norm_cfg = artifact.get("normalize") or {}
    normalized = normalize_ocr_text(
        text,
        strip=bool(norm_cfg.get("strip", True)),
        fullwidth_to_halfwidth=bool(norm_cfg.get("fullwidth_to_halfwidth", True)),
    )
    if not normalized:
        return None

    whitelist = {str(x) for x in (artifact.get("whitelist") or [])}
    if normalized in whitelist:
        return None

    blacklist = artifact.get("blacklist") or {}
    if not blacklist.get("enabled", True):
        return None

    chars = {str(x) for x in (blacklist.get("chars") or [])}
    if normalized in chars:
        return "blacklist"
    return None


# ---------- 框几何 ----------
def _as_box(box: List[float]) -> Box:
    """将列表前 4 个元素转为 (x1, y1, x2, y2) 元组。"""
    x1, y1, x2, y2 = (float(v) for v in box[:4])
    return x1, y1, x2, y2


def box_area(box: List[float]) -> float:
    """计算 AABB 框面积。"""
    x1, y1, x2, y2 = _as_box(box)
    return max(0.0, x2 - x1) * max(0.0, y2 - y1)


def expand_box(box: List[float], pad: float) -> Box:
    """AABB 四边外扩 pad 像素。"""
    x1, y1, x2, y2 = _as_box(box)
    return x1 - pad, y1 - pad, x2 + pad, y2 + pad


def box_iou(a: List[float], b: List[float]) -> float:
    """计算两个 AABB 框的 IoU。"""
    ax1, ay1, ax2, ay2 = _as_box(a)
    bx1, by1, bx2, by2 = _as_box(b)
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    if inter <= 0:
        return 0.0
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    return inter / (area_a + area_b - inter + 1e-6)


def ioa_small_in_large(large: Box, small: List[float]) -> float:
    """小框面积中有多少比例落在大框（AABB）内。

    Args:
        large: 大框 AABB 元组。
        small: 小框坐标列表。

    Returns:
        交集面积 / 小框面积。
    """
    lx1, ly1, lx2, ly2 = large
    sx1, sy1, sx2, sy2 = _as_box(small)
    ix1, iy1 = max(lx1, sx1), max(ly1, sy1)
    ix2, iy2 = min(lx2, sx2), min(ly2, sy2)
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    sa = max(0.0, sx2 - sx1) * max(0.0, sy2 - sy1)
    return inter / sa if sa > 1e-6 else 0.0


def _new_row(text: str, box: List, score: float) -> Dict[str, Any]:
    """构造单条 OCR row 字典。"""
    return {
        "text": text,
        "box": [float(v) for v in box],
        "score": float(score),
    }


def _active_indices(rows: List[Dict[str, Any]]) -> List[int]:
    """返回未被标记为 filtered 的 row 索引列表。"""
    return [i for i, r in enumerate(rows) if not r.get("filtered")]


def _action_mode(cfg_section: Dict[str, Any]) -> str:
    """解析子模块 action_mode，非法值回退为 drop。"""
    mode = str(cfg_section.get("action_mode", "drop")).strip().lower()
    return mode if mode in ("drop", "tag") else "drop"


def _drop_filtered_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """移除已标记 filtered 的 row。"""
    return [r for r in rows if not r.get("filtered")]


def _mark_filtered(row: Dict[str, Any], rule: str) -> None:
    """为 row 写入 filtered 标记与 filter_rule。"""
    row["filtered"] = True
    row["filter_rule"] = rule


def _row_snapshot(row: Dict[str, Any]) -> Dict[str, Any]:
    """提取 row 关键字段快照，用于 report 中的 suppressed 列表。"""
    return {
        "text": row.get("text"),
        "box": list(row.get("box") or []),
        "score": float(row.get("score", 0)),
        "filter_rule": row.get("filter_rule"),
    }


# ---------- 文本纠错 ----------
_SHI_BETWEEN_DIGITS_RE = re.compile(r"(?<=\d)\s*士\s*(?=\d)")
_LEADING_MINUS_RE = re.compile(r"^\s*[-−－]\s*(?=\S)")


def correct_shi_to_plus_minus(text: str) -> str:
    """「士」夹在数字之间（去空格后）时替换为「±」。"""
    if "士" not in text:
        return text
    return _SHI_BETWEEN_DIGITS_RE.sub("±", text)


def correct_strip_leading_minus(text: str) -> str:
    """去掉开头的负号（尺寸标注中不存在负数，多为尺寸线误识别）。"""
    if not text:
        return text
    return _LEADING_MINUS_RE.sub("", text, count=1)


def _apply_text_correction_rule(
    rows: List[Dict[str, Any]],
    *,
    rule: str,
    transform,
) -> List[Dict[str, Any]]:
    """对 rows 逐条应用单条文本纠错规则并记录修正项。"""
    corrections: List[Dict[str, Any]] = []
    for row in rows:
        before = str(row.get("text", ""))
        after = transform(before)
        if after == before:
            continue
        row["text"] = after
        row["text_corrected"] = True
        row["text_correction_rule"] = rule
        corrections.append({"text_before": before, "text_after": after, "rule": rule})
    return corrections


def apply_text_corrections(
    rows: List[Dict[str, Any]], cfg: Dict[str, Any]
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """OCR 识别文本纠错（在伪影/去重之前执行）。

    Args:
        rows: OCR row 字典列表。
        cfg: 后处理配置字典。

    Returns:
        纠错后的 rows 与 text_corrections 报告字典。
    """
    section = cfg.get("text_corrections") or {}
    enabled = bool(cfg.get("enabled", False) and section.get("enabled", False))
    shi_cfg = section.get("shi_to_plus_minus") or {}
    minus_cfg = section.get("strip_leading_minus") or {}
    shi_enabled = enabled and bool(shi_cfg.get("enabled", False))
    minus_enabled = enabled and bool(minus_cfg.get("enabled", False))

    shi_corrections: List[Dict[str, Any]] = []
    minus_corrections: List[Dict[str, Any]] = []
    if shi_enabled:
        shi_corrections = _apply_text_correction_rule(
            rows, rule="shi_to_plus_minus", transform=correct_shi_to_plus_minus
        )
    if minus_enabled:
        minus_corrections = _apply_text_correction_rule(
            rows, rule="strip_leading_minus", transform=correct_strip_leading_minus
        )

    report = {
        "enabled": enabled,
        "shi_to_plus_minus": {
            "enabled": shi_enabled,
            "total_corrected": len(shi_corrections),
            "corrections": shi_corrections,
        },
        "strip_leading_minus": {
            "enabled": minus_enabled,
            "total_corrected": len(minus_corrections),
            "corrections": minus_corrections,
        },
    }
    return rows, report


# ---------- 各阶段后处理 ----------
def apply_artifact_filter(
    rows: List[Dict[str, Any]], cfg: Dict[str, Any]
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """伪影黑名单过滤阶段。

    Args:
        rows: OCR row 字典列表。
        cfg: 后处理配置字典。

    Returns:
        过滤后的 rows 与 artifact_filter 报告字典。
    """
    artifact = cfg.get("artifact_filter") or {}
    enabled = bool(cfg.get("enabled", False) and artifact.get("enabled", False))
    action_mode = _action_mode(artifact)
    suppressed: List[Dict[str, Any]] = []

    if enabled:
        for row in rows:
            rule = classify_artifact(str(row.get("text", "")), cfg)
            if rule:
                _mark_filtered(row, rule)
                suppressed.append(_row_snapshot(row))

    out = _drop_filtered_rows(rows) if enabled and action_mode == "drop" else rows
    report = {
        "enabled": enabled,
        "action_mode": action_mode,
        "total_in": len(rows),
        "total_suppressed": len(suppressed),
        "total_out": len(out),
        "suppressed": suppressed,
    }
    return out, report


def apply_overlap_dedup(
    rows: List[Dict[str, Any]], cfg: Dict[str, Any]
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """同视角重叠框去重：IoU 超阈值的框保留高分/大面积者。

    Args:
        rows: OCR row 字典列表。
        cfg: 后处理配置字典。

    Returns:
        去重后的 rows 与 overlap_dedup 报告字典。
    """
    overlap = cfg.get("overlap_dedup") or {}
    enabled = bool(cfg.get("enabled", False) and overlap.get("enabled", False))
    action_mode = _action_mode(overlap)
    iou_thresh = float(overlap.get("iou_thresh", 0.5))
    suppressed: List[Dict[str, Any]] = []

    if enabled:
        active = _active_indices(rows)
        # 高分、大面积者优先保留
        order = sorted(
            active,
            key=lambda i: (-float(rows[i].get("score", 0)), -box_area(rows[i]["box"]), i),
        )
        kept: List[int] = []
        for i in order:
            if rows[i].get("filtered"):
                continue
            drop = False
            for k in kept:
                if box_iou(rows[i]["box"], rows[k]["box"]) >= iou_thresh:
                    _mark_filtered(rows[i], "overlap")
                    suppressed.append(_row_snapshot(rows[i]))
                    drop = True
                    break
            if not drop:
                kept.append(i)

    out = _drop_filtered_rows(rows) if enabled and action_mode == "drop" else rows
    report = {
        "enabled": enabled,
        "action_mode": action_mode,
        "iou_thresh": iou_thresh,
        "total_in": len(rows),
        "total_suppressed": len(suppressed),
        "total_out": len(out),
        "suppressed": suppressed,
    }
    return out, report


def apply_nested_dedup(
    rows: List[Dict[str, Any]], cfg: Dict[str, Any]
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """嵌套框去重：大框包含多个小框时按分数策略保留一组中的胜者。

    Args:
        rows: OCR row 字典列表。
        cfg: 后处理配置字典。

    Returns:
        去重后的 rows 与 nested_dedup 报告字典。
    """
    nesting = cfg.get("nested_dedup") or {}
    enabled = bool(cfg.get("enabled", False) and nesting.get("enabled", False))
    action_mode = _action_mode(nesting)
    iou_thresh = float(nesting.get("iou_thresh", 0.5))
    cover_frac = float(nesting.get("cover_frac", 0.72))
    min_area_ratio = float(nesting.get("min_area_ratio", 1.5))
    large_pad = float(nesting.get("large_pad", 4.0))
    min_contained = int(nesting.get("min_contained", 1))
    rec_high = float(nesting.get("rec_high", 0.95))
    suppressed: List[Dict[str, Any]] = []
    groups_resolved = 0

    if enabled:
        active = _active_indices(rows)
        large_order = sorted(
            active,
            key=lambda i: (-box_area(rows[i]["box"]), -float(rows[i].get("score", 0)), i),
        )
        nested_suppressed: Set[int] = set()

        for i in large_order:
            if i in nested_suppressed or rows[i].get("filtered"):
                continue
            large_area = box_area(rows[i]["box"])
            if large_area <= 1e-6:
                continue
            large_exp = expand_box(rows[i]["box"], large_pad)

            contained: List[int] = []
            for j in active:
                if j == i or j in nested_suppressed or rows[j].get("filtered"):
                    continue
                small_area = box_area(rows[j]["box"])
                if small_area <= 1e-6 or small_area >= large_area:
                    continue
                if large_area / small_area < min_area_ratio:
                    continue
                if box_iou(rows[i]["box"], rows[j]["box"]) >= iou_thresh:
                    continue
                if ioa_small_in_large(large_exp, rows[j]["box"]) >= cover_frac:
                    contained.append(j)

            if len(contained) < min_contained:
                continue

            group = [i] + contained
            if float(rows[i].get("score", 0)) >= rec_high:
                winner = i
            else:
                winner = max(group, key=lambda k: (float(rows[k].get("score", 0)), box_area(rows[k]["box"]), -k))

            for j in group:
                if j == winner or j in nested_suppressed:
                    continue
                _mark_filtered(rows[j], "nested")
                nested_suppressed.add(j)
                suppressed.append(_row_snapshot(rows[j]))
            groups_resolved += 1

    out = _drop_filtered_rows(rows) if enabled and action_mode == "drop" else rows
    report = {
        "enabled": enabled,
        "action_mode": action_mode,
        "iou_thresh": iou_thresh,
        "cover_frac": cover_frac,
        "min_area_ratio": min_area_ratio,
        "large_pad": large_pad,
        "min_contained": min_contained,
        "rec_high": rec_high,
        "groups_resolved": groups_resolved,
        "total_in": len(rows),
        "total_suppressed": len(suppressed),
        "total_out": len(out),
        "suppressed": suppressed,
    }
    return out, report


def postprocess_ocr_results(
    texts: List[str],
    boxes: List,
    scores: Optional[List[float]] = None,
    cfg: Optional[Dict[str, Any]] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """OCR 后处理流水线：文本纠错 → 伪影黑名单 → 重叠去重 → 嵌套去重。

    各子模块 ``action_mode=drop`` 时该步被抑制条目不再进入后续步骤；
    ``action_mode=tag`` 时保留条目并写入 ``filtered`` / ``filter_rule``。

    Args:
        texts: 识别文本列表。
        boxes: 对应检测框列表（每项为 [x1, y1, x2, y2]）。
        scores: 识别分数列表；为 None 时默认全 1.0。
        cfg: 后处理配置字典。

    Returns:
        处理后的 row 字典列表与完整 report 统计字典。
    """
    cfg = cfg or {}
    if scores is None:
        scores = [1.0] * len(texts)

    rows = [_new_row(t, b, s) for t, b, s in zip(texts, boxes, scores)]
    total_in = len(rows)

    rows, text_report = apply_text_corrections(rows, cfg)
    rows, artifact_report = apply_artifact_filter(rows, cfg)
    rows, overlap_report = apply_overlap_dedup(rows, cfg)
    rows, nested_report = apply_nested_dedup(rows, cfg)

    report: Dict[str, Any] = {
        "enabled": bool(cfg.get("enabled", False)),
        "total_in": total_in,
        "total_out": len(rows),
        "text_corrections": text_report,
        "artifact_filter": artifact_report,
        "overlap_dedup": overlap_report,
        "nested_dedup": nested_report,
    }
    return rows, report


# ---------- 导出与日志工具 ----------
def ocr_row_mark_tag(row: Dict[str, Any]) -> str:
    """导出用：根据 filter_rule 返回 CSV「标记」列文案。"""
    if not row.get("filtered"):
        return ""
    rule = str(row.get("filter_rule") or "").strip()
    return _FILTER_RULE_TAGS.get(rule, "过滤")


def rows_to_parallel(rows: List[Dict[str, Any]]) -> Tuple[List[str], List, List[float]]:
    """将 row 字典列表拆回平行的 texts / boxes / scores 三列。"""
    texts = [str(r["text"]) for r in rows]
    boxes = [r["box"] for r in rows]
    scores = [float(r["score"]) for r in rows]
    return texts, boxes, scores


def save_ocr_postprocess_log(
    report: Dict[str, Any],
    out_dir: str,
    stem: str,
    *,
    save: bool = True,
) -> Optional[str]:
    """将后处理 report 写入 JSON 日志文件。

    Args:
        report: 后处理统计报告字典。
        out_dir: 输出目录。
        stem: 文件名 stem。
        save: 为 False 时跳过写入并返回 None。

    Returns:
        写入的文件路径；跳过时返回 None。
    """
    if not save:
        return None
    path = os.path.join(out_dir, f"{stem}_ocr_postprocess.json")
    os.makedirs(out_dir, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    return path


def save_artifact_filter_log(
    report: Dict[str, Any],
    out_dir: str,
    stem: str,
    *,
    save: bool = True,
) -> Optional[str]:
    """兼容旧名：写入完整后处理报告。"""
    return save_ocr_postprocess_log(report, out_dir, stem, save=save)


def print_ocr_postprocess_summary(report: Dict[str, Any]) -> None:
    """在控制台打印后处理各阶段摘要统计。"""
    if not report.get("enabled"):
        return
    total_in = int(report.get("total_in", 0))
    total_out = int(report.get("total_out", 0))
    print(f"OCR 后处理: {total_in} → {total_out}")

    tc = report.get("text_corrections") or {}
    if tc.get("enabled"):
        shi = tc.get("shi_to_plus_minus") or {}
        if shi.get("enabled"):
            n = int(shi.get("total_corrected", 0))
            print(f"  文本纠错 (士→±): 修正 {n} 条")
        minus = tc.get("strip_leading_minus") or {}
        if minus.get("enabled"):
            n = int(minus.get("total_corrected", 0))
            print(f"  文本纠错 (去首负号): 修正 {n} 条")

    for key, label in (
        ("artifact_filter", "伪影过滤"),
        ("overlap_dedup", "重叠去重"),
        ("nested_dedup", "嵌套去重"),
    ):
        sec = report.get(key) or {}
        if not sec.get("enabled"):
            continue
        n_sup = int(sec.get("total_suppressed", 0))
        mode = sec.get("action_mode", "drop")
        extra = ""
        if key == "nested_dedup":
            extra = f", 组数={sec.get('groups_resolved', 0)}"
        print(f"  {label} ({mode}): 抑制 {n_sup}{extra}")


def print_artifact_filter_summary(report: Dict[str, Any]) -> None:
    """兼容旧调用。"""
    print_ocr_postprocess_summary(report)
