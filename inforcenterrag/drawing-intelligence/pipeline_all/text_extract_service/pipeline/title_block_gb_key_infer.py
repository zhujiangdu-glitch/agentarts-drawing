"""国标默认标题栏：为缺键的「值」补 label（可开关，默认关闭）。

仅处理四个键：单位名称 / 图样名称 / 图样代号 / 材料标记。
依据几何相对位置，不做值形态启发式。

**不改动原文本轨绑框**；开关打开时，仅在本后处理内：
1) 对仍无框的 title 行做与评测台同级的 OCR 软匹配（去空格/括号 + 多行拼接）；
2) 再按几何补键（含「仅厂名+材料」托底）。
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

# 标准键（补全目标）
KEY_UNIT = "单位名称"
KEY_NAME = "图样名称"
KEY_CODE = "图样代号"
KEY_MATERIAL = "材料标记"
GB_KEYS = (KEY_UNIT, KEY_NAME, KEY_CODE, KEY_MATERIAL)

_MATERIAL_EXCLUDE = frozenset(
    {
        "阶段标记",
        "图样标记",
        "重量",
        "比例",
        "共张",
        "第张",
        "共页",
        "第页",
    }
)

_WS_RE = re.compile(r"[\s\u3000]+")
_EMPTY_VALS = frozenset({"", "none", "null", "nil", "-", "—", "无"})


def title_block_infer_gb_keys_enabled() -> bool:
    """环境变量优先：PDF_TITLE_BLOCK_INFER_GB_KEYS=1/true/on。"""
    raw = str(os.environ.get("PDF_TITLE_BLOCK_INFER_GB_KEYS", "") or "").strip().lower()
    if raw:
        return raw in ("1", "true", "yes", "on")
    return False


def _norm_text(s: Any) -> str:
    return _WS_RE.sub("", str(s or "").strip())


def _norm_label(s: Any) -> str:
    t = _norm_text(s)
    return t.strip("()（）[]【】:：")


def _ocr_text_compact(s: Any) -> str:
    """与评测台展示层一致：去空白 + 全半角括号/标点归一。"""
    t = re.sub(r"[\s\u3000]+", "", str(s or "").strip())
    for a, b in (
        ("（", "("),
        ("）", ")"),
        ("【", "["),
        ("】", "]"),
        ("，", ","),
        ("：", ":"),
        ("－", "-"),
        ("—", "-"),
    ):
        t = t.replace(a, b)
    return t


def _row_box(row: Dict[str, Any]) -> Optional[Tuple[float, float, float, float]]:
    for key in ("box_page_norm", "box_page", "box"):
        b = row.get(key)
        if isinstance(b, (list, tuple)) and len(b) >= 4:
            try:
                x1, y1, x2, y2 = float(b[0]), float(b[1]), float(b[2]), float(b[3])
            except (TypeError, ValueError):
                continue
            if x2 < x1:
                x1, x2 = x2, x1
            if y2 < y1:
                y1, y2 = y2, y1
            return (x1, y1, x2, y2)
    return None


def _center(box: Tuple[float, float, float, float]) -> Tuple[float, float]:
    x1, y1, x2, y2 = box
    return ((x1 + x2) / 2.0, (y1 + y2) / 2.0)


def _value_of(row: Dict[str, Any]) -> str:
    v = row.get("value")
    if v is None:
        return ""
    s = str(v).strip()
    if s.lower() in _EMPTY_VALS:
        return ""
    return s


def _label_of(row: Dict[str, Any]) -> str:
    return _norm_label(row.get("label"))


def _existing_gb_keys(rows: Sequence[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        lab = _label_of(row)
        if lab in GB_KEYS and lab not in out:
            out[lab] = row
    return out


def _is_assignable_row(row: Dict[str, Any], reserved_keys: Sequence[str]) -> bool:
    if not _value_of(row):
        return False
    lab = _label_of(row)
    if not lab:
        return True
    return lab in reserved_keys


def _pick_right_column(
    items: List[Tuple[Dict[str, Any], Tuple[float, float, float, float]]],
) -> List[Tuple[Dict[str, Any], Tuple[float, float, float, float]]]:
    if not items:
        return []
    with_cx = [(_center(b)[0], r, b) for r, b in items]
    max_cx = max(t[0] for t in with_cx)
    min_x1 = min(b[0] for _, b in items)
    max_x2 = max(b[2] for _, b in items)
    span = max(max_x2 - min_x1, 1e-6)
    tol = max(span * 0.06, 25.0)
    right = [(r, b) for cx, r, b in with_cx if max_cx - cx <= tol]
    return right or items


def _assign_label(row: Dict[str, Any], key: str) -> None:
    row["label"] = key
    row["_gb_key_inferred"] = True


# ─── 仅补键开关打开时：软匹配 OCR 补框（不改原文本轨）─────────────────


def _ocr_line_reading_key(ln: Dict[str, Any]) -> Tuple[float, float, int]:
    box = ln.get("box_page_norm") or ln.get("box_page")
    try:
        ii = int(ln["index"])
    except (TypeError, ValueError, KeyError):
        ii = 0
    if isinstance(box, (list, tuple)) and len(box) >= 4:
        try:
            x1, y1, x2, y2 = float(box[0]), float(box[1]), float(box[2]), float(box[3])
            return ((y1 + y2) / 2.0, (x1 + x2) / 2.0, ii)
        except (TypeError, ValueError):
            pass
    return (0.0, 0.0, ii)


def _merge_ocr_boxes(indices: Sequence[int], by_idx: Dict[int, Dict[str, Any]]) -> Optional[List[float]]:
    boxes: List[List[float]] = []
    for i in indices:
        ln = by_idx.get(int(i))
        if not isinstance(ln, dict):
            continue
        b = ln.get("box_page_norm") or ln.get("box_page")
        if isinstance(b, (list, tuple)) and len(b) >= 4:
            try:
                boxes.append([float(b[0]), float(b[1]), float(b[2]), float(b[3])])
            except (TypeError, ValueError):
                continue
    if not boxes:
        return None
    return [
        round(min(b[0] for b in boxes), 2),
        round(min(b[1] for b in boxes), 2),
        round(max(b[2] for b in boxes), 2),
        round(max(b[3] for b in boxes), 2),
    ]


def _find_soft_ocr_indices(
    target: str,
    ocr_lines: List[Dict[str, Any]],
    occupied: set,
) -> List[int]:
    """精确 → 归一化整词 → 相邻多行拼接（同行按左→右）。"""
    want_raw = str(target or "").strip()
    want = _ocr_text_compact(want_raw)
    if not want:
        return []
    by_idx: Dict[int, Dict[str, Any]] = {}
    exact: List[int] = []
    compact_hits: List[int] = []
    free: List[Dict[str, Any]] = []
    for ln in ocr_lines:
        if not isinstance(ln, dict) or "index" not in ln:
            continue
        try:
            ii = int(ln["index"])
        except (TypeError, ValueError):
            continue
        by_idx[ii] = ln
        raw = str(ln.get("text") or "").strip()
        if not raw:
            continue
        if ii in occupied:
            continue
        free.append(ln)
        if raw == want_raw:
            exact.append(ii)
        if _ocr_text_compact(raw) == want:
            compact_hits.append(ii)
    if exact:
        return exact[:1]
    if compact_hits:

        def _cy(i: int) -> float:
            b = (by_idx.get(i) or {}).get("box_page_norm") or (by_idx.get(i) or {}).get("box_page")
            if isinstance(b, (list, tuple)) and len(b) >= 4:
                try:
                    return (float(b[1]) + float(b[3])) / 2.0
                except (TypeError, ValueError):
                    pass
            return 0.0

        return [max(compact_hits, key=_cy)]

    if not free:
        return []

    # 按 y 聚成阅读行，行内按 x 左→右（避免 H62/聚碳酸酯因 cy 微差颠倒）
    keyed = [(_ocr_line_reading_key(ln), ln) for ln in free]
    keyed.sort(key=lambda t: t[0])
    heights: List[float] = []
    for ln in free:
        b = ln.get("box_page_norm") or ln.get("box_page")
        if isinstance(b, (list, tuple)) and len(b) >= 4:
            try:
                heights.append(abs(float(b[3]) - float(b[1])))
            except (TypeError, ValueError):
                pass
    y_tol = max(8.0, (sorted(heights)[len(heights) // 2] if heights else 12.0) * 0.7)
    rows_grp: List[List[Dict[str, Any]]] = []
    for (_cy, _cx, _ii), ln in keyed:
        if not rows_grp:
            rows_grp.append([ln])
            continue
        prev = rows_grp[-1][0]
        pcy = _ocr_line_reading_key(prev)[0]
        if abs(_cy - pcy) <= y_tol:
            rows_grp[-1].append(ln)
        else:
            rows_grp.append([ln])
    ordered: List[Dict[str, Any]] = []
    for grp in rows_grp:
        grp.sort(key=lambda ln: _ocr_line_reading_key(ln)[1])  # x
        ordered.extend(grp)

    texts = [_ocr_text_compact(ln.get("text")) for ln in ordered]
    idxs: List[int] = []
    for ln in ordered:
        try:
            idxs.append(int(ln["index"]))
        except (TypeError, ValueError):
            idxs.append(-1)
    n = len(ordered)
    max_win = min(6, n, max(1, len(want)))
    for win in range(max_win, 0, -1):
        for i0 in range(0, n - win + 1):
            if any(idxs[i0 + k] < 0 for k in range(win)):
                continue
            if "".join(texts[i0 : i0 + win]) == want:
                return [idxs[i0 + k] for k in range(win)]
    return []


def soft_bind_missing_title_boxes(
    title_rows: Any,
    ocr_data_by_crop: Optional[Dict[str, Any]],
) -> None:
    """仅补键路径：给无框的 title 行软匹配 OCR 并写 box_page_norm。

    不修改原文本轨默认绑框；仅在开关打开时由 apply_gb_key_infer_to_merged 调用。
    """
    if not isinstance(title_rows, list) or not ocr_data_by_crop:
        return
    occupied: Dict[str, set] = {}
    # 先登记已有索引，避免抢框
    for row in title_rows:
        if not isinstance(row, dict):
            continue
        cid = str(row.get("_source_crop") or "")
        occ = occupied.setdefault(cid, set())
        for x in row.get("ocr_line_indices") or []:
            try:
                occ.add(int(x))
            except (TypeError, ValueError):
                continue

    for row in title_rows:
        if not isinstance(row, dict):
            continue
        if _row_box(row):
            continue
        val = _value_of(row)
        if not val:
            continue
        cid = str(row.get("_source_crop") or "")
        payload = ocr_data_by_crop.get(cid) if cid else None
        if not isinstance(payload, dict):
            # 尝试任意 crop 的 lines 并集（少数缺 _source_crop）
            lines: List[Dict[str, Any]] = []
            for p in ocr_data_by_crop.values():
                if isinstance(p, dict):
                    lines.extend([ln for ln in (p.get("lines") or []) if isinstance(ln, dict)])
            occ: set = set()
            for s in occupied.values():
                occ |= s
        else:
            lines = [ln for ln in (payload.get("lines") or []) if isinstance(ln, dict)]
            occ = occupied.setdefault(cid, set())
        if not lines:
            continue
        ids = _find_soft_ocr_indices(val, lines, occ)
        if not ids:
            # 再试 label+value 拼接少见；仅 value 即可
            continue
        by_idx = {}
        for ln in lines:
            try:
                by_idx[int(ln["index"])] = ln
            except (TypeError, ValueError, KeyError):
                continue
        box = _merge_ocr_boxes(ids, by_idx)
        if not box:
            continue
        row["ocr_line_indices"] = list(ids)
        row["box_page_norm"] = box
        row["_gb_box_soft_bound"] = True
        for i in ids:
            occ.add(i)


def infer_gb_title_block_keys(
    title_rows: Any,
    *,
    extra_rows: Optional[Sequence[Any]] = None,
) -> List[Any]:
    """就地为 title_block 行补国标缺键；返回同一列表。"""
    if not isinstance(title_rows, list):
        return title_rows

    rows: List[Dict[str, Any]] = [r for r in title_rows if isinstance(r, dict)]
    existing = _existing_gb_keys(rows)
    need = [k for k in GB_KEYS if k not in existing]
    if not need:
        return title_rows

    spatial: List[Tuple[Dict[str, Any], Tuple[float, float, float, float], str]] = []
    for row in rows:
        box = _row_box(row)
        if not box or not _value_of(row):
            continue
        spatial.append((row, box, "title"))
    for row in extra_rows or []:
        if not isinstance(row, dict):
            continue
        box = _row_box(row)
        if not box or not _value_of(row):
            continue
        spatial.append((row, box, "extra"))

    if not spatial:
        return title_rows

    right_keys = [KEY_UNIT, KEY_NAME, KEY_CODE]
    occupied_ids = {id(existing[k]) for k in existing}

    title_assignable = [
        (r, b)
        for r, b, src in spatial
        if src == "title"
        and id(r) not in occupied_ids
        and _is_assignable_row(r, right_keys)
    ]

    all_for_col = [(r, b) for r, b, _ in spatial]
    right_col = _pick_right_column(all_for_col)
    right_title = [(r, b) for r, b in right_col if any(r is t for t, _ in title_assignable)]
    if len(right_title) < 1 and title_assignable:
        right_title = _pick_right_column(title_assignable)

    right_title.sort(key=lambda it: (_center(it[1])[1], _center(it[1])[0]))
    if len(right_title) > 3:
        right_title = right_title[:3]

    assigned_rows = set()
    right_ids = {id(r) for r, _ in right_title}

    if len(right_title) >= 2:
        for slot_i, key in enumerate(right_keys):
            if key not in need:
                er = existing.get(key)
                if er is not None and slot_i < len(right_title) and right_title[slot_i][0] is er:
                    assigned_rows.add(id(er))
                continue
            if slot_i >= len(right_title):
                break
            row, _box = right_title[slot_i]
            if id(row) in assigned_rows or id(row) in occupied_ids:
                continue
            if not _is_assignable_row(row, right_keys):
                continue
            _assign_label(row, key)
            existing[key] = row
            assigned_rows.add(id(row))
            need = [k for k in need if k != key]
    elif len(right_title) == 1 and KEY_UNIT in need:
        # 托底：客观只有右栏厂名（+左侧材料）时，最右栏该值即单位名称
        row, _box = right_title[0]
        if _is_assignable_row(row, right_keys) and id(row) not in occupied_ids:
            _assign_label(row, KEY_UNIT)
            existing[KEY_UNIT] = row
            assigned_rows.add(id(row))
            need = [k for k in need if k != KEY_UNIT]

    if KEY_MATERIAL not in need:
        return title_rows

    unit_row = existing.get(KEY_UNIT)
    if unit_row is None:
        return title_rows
    unit_box = _row_box(unit_row)
    if unit_box is None:
        return title_rows
    ux, uy = _center(unit_box)
    box_h = max(unit_box[3] - unit_box[1], 1e-6)
    box_w = max(unit_box[2] - unit_box[0], 1e-6)
    left_gap = max(box_w * 0.35, 40.0)

    material_cands: List[Tuple[float, Dict[str, Any]]] = []
    for row, box, src in spatial:
        if src != "title":
            continue
        if id(row) == id(unit_row) or id(row) in assigned_rows:
            continue
        if id(row) in occupied_ids or id(row) in right_ids:
            continue
        if not _is_assignable_row(row, (KEY_MATERIAL,)):
            continue
        lab = _label_of(row)
        if lab in (KEY_UNIT, KEY_NAME, KEY_CODE):
            continue
        val_n = _norm_text(row.get("value"))
        if val_n in _MATERIAL_EXCLUDE or lab in _MATERIAL_EXCLUDE:
            continue
        cx, cy = _center(box)
        if cx > ux - left_gap:
            continue
        if cy < uy - box_h * 1.2:
            continue
        dist = (ux - cx) ** 2 + (cy - uy) ** 2
        material_cands.append((dist, row))

    if material_cands:
        material_cands.sort(key=lambda t: t[0])
        _assign_label(material_cands[0][1], KEY_MATERIAL)

    return title_rows


def apply_gb_key_infer_to_merged(
    merged: Dict[str, Any],
    *,
    ocr_data_by_crop: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """对 merged 应用补键（受开关控制；不改默认抽取语义）。"""
    if not isinstance(merged, dict):
        return merged
    if not title_block_infer_gb_keys_enabled():
        return merged
    try:
        tb = merged.get("title_block")
        if ocr_data_by_crop:
            soft_bind_missing_title_boxes(tb, ocr_data_by_crop)
        bom = merged.get("bom") if isinstance(merged.get("bom"), list) else None
        infer_gb_title_block_keys(tb, extra_rows=bom)
    except Exception:  # noqa: BLE001
        logger.exception("title_block GB 缺键补全失败（已跳过，不影响主结果）")
    return merged
