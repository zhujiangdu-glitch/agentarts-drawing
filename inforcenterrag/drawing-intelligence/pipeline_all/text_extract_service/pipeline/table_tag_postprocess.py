"""Table 打标后处理校验（可配置）：检测异常 → 可选 VLM 复判 / OCR 纠偏。

规则（均可独立开关）：
1. multi_title_block — 同页多个 title_block → 复判
2. bottom_right_missing_title — 右下大表缺 title_block → 复判
3. title_only — 切片仅为 title_block → 复判（常漏 revisions）
4. bom_vs_body_ocr — OCR 无明细表头词却标了 bom → 纠偏为 bom_body_only
5. multi_bom — 同页多个 bom（主列）→ 复判
6. additional_in_bottom_right — 右下大表标了 additional_block → 复判
7. title_add_bom_ocr — 已有 title_block 且 OCR 有明细表头词 → 自动补 bom
8. page_missing_title — 全页无 title_block → 对右下大表（或最大表）复判
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

TAG_TITLE = "title_block"
TAG_BOM = "bom"
TAG_BOM_BODY_ONLY = "bom_body_only"
TAG_REVISIONS = "revisions"
TAG_ADDITIONAL = "additional_block"
TAG_OTHER = "other"

_BOM_HEADER_TOKENS = (
    "序号",
    "代号",
    "图号",
    "标准号",
    "名称",
    "数量",
    "材料",
    "单件",
    "总计",
    "重量",
    "备注",
)

_DEFAULT_RULES = {
    "multi_title_block": True,
    "bottom_right_missing_title": True,
    "title_only": True,
    "bom_vs_body_ocr": True,
    "multi_bom": True,
    "additional_in_bottom_right": True,
    "title_add_bom_ocr": True,
    "page_missing_title": True,
}


@dataclass
class TagPostprocessConfig:
    enabled: bool = False
    rejudge: bool = True
    include_reason_in_prompt: bool = True
    max_rejudge_rounds: int = 1
    # 右下判定：以全图中心 (0.5,0.5) 为原点，表心落在右下象限（dx/dy > margin）
    bottom_right_margin: float = 0.0
    large_area_ratio: float = 0.06
    rules: Dict[str, bool] = field(default_factory=lambda: dict(_DEFAULT_RULES))
    bom_vs_body_ocr_mode: str = "auto"
    title_add_bom_ocr_mode: str = "auto"
    # OCR 明细表头词命中数阈值（序号/代号/名称/数量/材料…）
    bom_vs_body_ocr_min_hits: int = 2
    title_add_bom_ocr_min_hits: int = 2


@dataclass
class TagAnomaly:
    crop_id: str
    rule: str
    reason: str
    action: str = "rejudge"
    auto_tags: Optional[List[str]] = None


def _env_bool(name: str, default: bool) -> bool:
    raw = (os.environ.get(name) or "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return default


def load_tag_postprocess_config() -> TagPostprocessConfig:
    cfg = TagPostprocessConfig(
        enabled=_env_bool("TABLE_TAG_POSTPROCESS", False),
        rejudge=_env_bool("TABLE_TAG_POSTPROCESS_REJUDGE", True),
        include_reason_in_prompt=_env_bool(
            "TABLE_TAG_POSTPROCESS_REASON_IN_PROMPT", True
        ),
    )
    try:
        cfg.max_rejudge_rounds = max(
            1,
            int(
                os.environ.get("TABLE_TAG_POSTPROCESS_MAX_REJUDGE")
                or cfg.max_rejudge_rounds
            ),
        )
    except ValueError:
        pass
    mode = (os.environ.get("TABLE_TAG_POSTPROCESS_BOM_OCR_MODE") or "auto").strip().lower()
    if mode in ("auto", "rejudge", "off"):
        cfg.bom_vs_body_ocr_mode = mode
    add_mode = (
        os.environ.get("TABLE_TAG_POSTPROCESS_TITLE_ADD_BOM_MODE") or "auto"
    ).strip().lower()
    if add_mode in ("auto", "rejudge", "off"):
        cfg.title_add_bom_ocr_mode = add_mode
    for key in list(cfg.rules.keys()):
        env_key = f"TABLE_TAG_POSTPROCESS_RULE_{key.upper()}"
        if str(os.environ.get(env_key, "")).strip():
            cfg.rules[key] = _env_bool(env_key, cfg.rules[key])
    try:
        cfg.bottom_right_margin = float(
            os.environ.get("TABLE_TAG_POSTPROCESS_BR_MARGIN")
            or cfg.bottom_right_margin
        )
        cfg.large_area_ratio = float(
            os.environ.get("TABLE_TAG_POSTPROCESS_LARGE_AREA") or cfg.large_area_ratio
        )
        cfg.bom_vs_body_ocr_min_hits = max(
            1,
            int(
                os.environ.get("TABLE_TAG_POSTPROCESS_BOM_OCR_MIN_HITS")
                or cfg.bom_vs_body_ocr_min_hits
            ),
        )
        cfg.title_add_bom_ocr_min_hits = max(
            1,
            int(
                os.environ.get("TABLE_TAG_POSTPROCESS_TITLE_ADD_BOM_MIN_HITS")
                or cfg.title_add_bom_ocr_min_hits
            ),
        )
    except ValueError:
        pass
    return cfg


def _xyxy(meta: Dict[str, Any]) -> Optional[Tuple[float, float, float, float]]:
    raw = meta.get("page_xyxy") or meta.get("source_xyxy")
    if not isinstance(raw, (list, tuple)) or len(raw) < 4:
        return None
    try:
        x1, y1, x2, y2 = (float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3]))
    except (TypeError, ValueError):
        return None
    if x2 <= x1 or y2 <= y1:
        return None
    return x1, y1, x2, y2


def _page_size(metas: Sequence[Dict[str, Any]]) -> Tuple[float, float]:
    for m in metas:
        try:
            w = float(m.get("page_width") or 0)
            h = float(m.get("page_height") or 0)
        except (TypeError, ValueError):
            continue
        if w > 1 and h > 1:
            return w, h
    max_x = max_y = 0.0
    for m in metas:
        box = _xyxy(m)
        if not box:
            continue
        max_x = max(max_x, box[2])
        max_y = max(max_y, box[3])
    return (max_x or 1.0, max_y or 1.0)


def _geom(
    meta: Dict[str, Any], page_w: float, page_h: float
) -> Optional[Dict[str, float]]:
    box = _xyxy(meta)
    if not box or page_w <= 0 or page_h <= 0:
        return None
    x1, y1, x2, y2 = box
    return {
        "cx": (x1 + x2) / 2.0 / page_w,
        "cy": (y1 + y2) / 2.0 / page_h,
        "area": ((x2 - x1) * (y2 - y1)) / (page_w * page_h),
        "x2": x2 / page_w,
        "y2": y2 / page_h,
    }


def _is_bottom_right(g: Dict[str, float], cfg: TagPostprocessConfig) -> bool:
    """以全图中心为原点：表心相对位移 (dx, dy)，右下象限为 dx>margin 且 dy>margin。"""
    dx = g["cx"] - 0.5
    dy = g["cy"] - 0.5
    m = float(cfg.bottom_right_margin)
    return dx > m and dy > m


def _br_score(g: Dict[str, float]) -> float:
    """相对全图中心的右下程度：越大越靠右下。"""
    return (g["cx"] - 0.5) + (g["cy"] - 0.5)


def _pick_most_bottom_right(
    table_metas: Sequence[Dict[str, Any]],
    tags_by_crop: Dict[str, List[str]],
    page_w: float,
    page_h: float,
    cfg: TagPostprocessConfig,
) -> Optional[Tuple[str, float, List[str], Dict[str, float]]]:
    """全页所有 table 一起评比，选出最右下的一张。

    必须落在右下象限（相对全图中心），否则返回 None（例如所有表都在左半边）。
    """
    ranked: List[Tuple[float, str, float, List[str], Dict[str, float]]] = []
    for meta in table_metas:
        cid = str(meta.get("crop_id") or "")
        if not cid:
            continue
        g = _geom(meta, page_w, page_h)
        if not g:
            continue
        tags = list(tags_by_crop.get(cid) or [])
        ranked.append((_br_score(g), cid, g["area"], tags, g))
    if not ranked:
        return None
    ranked.sort(key=lambda x: x[0], reverse=True)
    _score, cid, area, tags, g = ranked[0]
    if not _is_bottom_right(g, cfg):
        return None
    return cid, area, tags, g


def _is_large(g: Dict[str, float], cfg: TagPostprocessConfig) -> bool:
    return g["area"] >= cfg.large_area_ratio


def _ocr_text_blob(ocr_lines: Optional[Sequence[Any]]) -> str:
    parts: List[str] = []
    for ln in ocr_lines or []:
        if isinstance(ln, dict):
            t = str(ln.get("text") or ln.get("t") or "")
        else:
            t = str(ln or "")
        if t.strip():
            parts.append(t)
    return re.sub(r"\s+", "", "".join(parts))


def count_bom_header_tokens(ocr_lines: Optional[Sequence[Any]]) -> int:
    blob = _ocr_text_blob(ocr_lines)
    if not blob:
        return 0
    return sum(1 for tok in _BOM_HEADER_TOKENS if tok in blob)


def ocr_has_bom_header_tokens(
    ocr_lines: Optional[Sequence[Any]],
    *,
    min_hits: int = 2,
) -> bool:
    return count_bom_header_tokens(ocr_lines) >= max(1, int(min_hits))


def detect_tag_anomalies(
    *,
    crop_metas: Sequence[Dict[str, Any]],
    tags_by_crop: Dict[str, List[str]],
    cfg: Optional[TagPostprocessConfig] = None,
    ocr_by_crop: Optional[Dict[str, Sequence[Any]]] = None,
) -> List[TagAnomaly]:
    cfg = cfg or load_tag_postprocess_config()
    if not cfg.enabled:
        return []

    page_w, page_h = _page_size(crop_metas)
    table_metas = [
        m
        for m in crop_metas
        if str(m.get("region_type") or "") == "table" and str(m.get("crop_id") or "")
    ]
    anomalies: List[TagAnomaly] = []
    seen: set[Tuple[str, str]] = set()

    def _add(a: TagAnomaly) -> None:
        key = (a.crop_id, a.rule)
        if key in seen:
            return
        seen.add(key)
        anomalies.append(a)

    title_ids = [
        str(m.get("crop_id"))
        for m in table_metas
        if TAG_TITLE in (tags_by_crop.get(str(m.get("crop_id"))) or [])
    ]
    bom_ids = [
        str(m.get("crop_id"))
        for m in table_metas
        if TAG_BOM in (tags_by_crop.get(str(m.get("crop_id"))) or [])
        and TAG_BOM_BODY_ONLY not in (tags_by_crop.get(str(m.get("crop_id"))) or [])
    ]

    if cfg.rules.get("multi_title_block") and len(title_ids) > 1:
        for cid in title_ids:
            others = [x for x in title_ids if x != cid]
            _add(
                TagAnomaly(
                    crop_id=cid,
                    rule="multi_title_block",
                    reason=(
                        f"同页出现多个 title_block（本裁片与 {', '.join(others)}）。"
                        "原则上每页通常只有一个主标题栏；请重新判断。"
                    ),
                    action="rejudge",
                )
            )

    if cfg.rules.get("multi_bom") and len(bom_ids) > 1:
        for cid in bom_ids:
            others = [x for x in bom_ids if x != cid]
            _add(
                TagAnomaly(
                    crop_id=cid,
                    rule="multi_bom",
                    reason=(
                        f"同页出现多个明细主列 bom（本裁片与 {', '.join(others)}）。"
                        "请核对是否有的应为 bom_body_only。"
                    ),
                    action="rejudge",
                )
            )

    br_pick = _pick_most_bottom_right(
        table_metas, tags_by_crop, page_w, page_h, cfg
    )
    all_large: List[Tuple[str, float, List[str]]] = []
    for meta in table_metas:
        cid = str(meta.get("crop_id") or "")
        tags = list(tags_by_crop.get(cid) or [])
        g = _geom(meta, page_w, page_h)
        if g and _is_large(g, cfg):
            all_large.append((cid, g["area"], tags))

        if cfg.rules.get("title_only") and tags == [TAG_TITLE]:
            _add(
                TagAnomaly(
                    crop_id=cid,
                    rule="title_only",
                    reason=(
                        "本裁片当前仅标 title_block。"
                        "若可见变更列表头/空变更区，应同时标 revisions。"
                    ),
                    action="rejudge",
                )
            )

        ocr_lines = (ocr_by_crop or {}).get(cid) if ocr_by_crop is not None else None

        if cfg.rules.get("bom_vs_body_ocr") and cfg.bom_vs_body_ocr_mode != "off":
            if TAG_BOM in tags and TAG_BOM_BODY_ONLY not in tags:
                if ocr_lines is not None and not ocr_has_bom_header_tokens(
                    ocr_lines, min_hits=cfg.bom_vs_body_ocr_min_hits
                ):
                    hits = count_bom_header_tokens(ocr_lines)
                    new_tags = [t for t in tags if t != TAG_BOM] + [TAG_BOM_BODY_ONLY]
                    reason = (
                        f"OCR 明细表头词命中 {hits} 个"
                        f"（阈值 {cfg.bom_vs_body_ocr_min_hits}），却标了 bom；"
                        "更可能是 bom_body_only。"
                    )
                    _add(
                        TagAnomaly(
                            crop_id=cid,
                            rule="bom_vs_body_ocr",
                            reason=reason,
                            action=(
                                "auto_fix"
                                if cfg.bom_vs_body_ocr_mode == "auto"
                                else "rejudge"
                            ),
                            auto_tags=new_tags
                            if cfg.bom_vs_body_ocr_mode == "auto"
                            else None,
                        )
                    )

        if (
            cfg.rules.get("title_add_bom_ocr")
            and cfg.title_add_bom_ocr_mode != "off"
            and TAG_TITLE in tags
            and TAG_BOM not in tags
            and TAG_BOM_BODY_ONLY not in tags
        ):
            if ocr_lines is not None and ocr_has_bom_header_tokens(
                ocr_lines, min_hits=cfg.title_add_bom_ocr_min_hits
            ):
                hits = count_bom_header_tokens(ocr_lines)
                new_tags = list(tags) + [TAG_BOM]
                reason = (
                    f"已含 title_block，且 OCR 明细表头词命中 {hits} 个"
                    f"（阈值 {cfg.title_add_bom_ocr_min_hits}），"
                    "但未标 bom；粘连明细主列时应补 bom。"
                )
                _add(
                    TagAnomaly(
                        crop_id=cid,
                        rule="title_add_bom_ocr",
                        reason=reason,
                        action=(
                            "auto_fix"
                            if cfg.title_add_bom_ocr_mode == "auto"
                            else "rejudge"
                        ),
                        auto_tags=new_tags
                        if cfg.title_add_bom_ocr_mode == "auto"
                        else None,
                    )
                )

    # 全页评比出的「最右下」表：缺 title / 误标 additional → 复判
    if br_pick:
        br_cid, _br_area, br_tags, _br_g = br_pick
        if cfg.rules.get("bottom_right_missing_title") and TAG_TITLE not in br_tags:
            _add(
                TagAnomaly(
                    crop_id=br_cid,
                    rule="bottom_right_missing_title",
                    reason=(
                        f"全页最右下表未标 title_block（当前 tags={br_tags}）。"
                        "右下含图名/图号/签署格的大表禁止标 other，应标 title_block"
                        "（常再加 revisions）。"
                    ),
                    action="rejudge",
                )
            )
        if (
            cfg.rules.get("additional_in_bottom_right")
            and TAG_ADDITIONAL in br_tags
        ):
            _add(
                TagAnomaly(
                    crop_id=br_cid,
                    rule="additional_in_bottom_right",
                    reason=(
                        "全页最右下表被标为 additional_block；更可能是 title_block"
                        "（± revisions / bom），禁止标 other。"
                    ),
                    action="rejudge",
                )
            )

    if cfg.rules.get("page_missing_title") and not title_ids:
        target_cid = ""
        if br_pick:
            target_cid = br_pick[0]
        elif all_large:
            all_large.sort(key=lambda x: x[1], reverse=True)
            target_cid = all_large[0][0]
        elif table_metas:
            target_cid = str(table_metas[0].get("crop_id") or "")
        if target_cid:
            cur = list(tags_by_crop.get(target_cid) or [])
            _add(
                TagAnomaly(
                    crop_id=target_cid,
                    rule="page_missing_title",
                    reason=(
                        "本页所有 table 均无 title_block。"
                        f"请重判 {target_cid}（当前 tags={cur}）："
                        "右下大表禁止标 other，应标 title_block（± revisions）。"
                    ),
                    action="rejudge",
                )
            )

    return anomalies


def apply_auto_fixes(
    tags_by_crop: Dict[str, List[str]],
    anomalies: Sequence[TagAnomaly],
) -> Dict[str, List[str]]:
    changed: Dict[str, List[str]] = {}
    for a in anomalies:
        if a.action != "auto_fix" or not a.auto_tags:
            continue
        tags_by_crop[a.crop_id] = list(a.auto_tags)
        changed[a.crop_id] = list(a.auto_tags)
    return changed


def rejudge_targets(anomalies: Sequence[TagAnomaly]) -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = {}
    for a in anomalies:
        if a.action != "rejudge":
            continue
        out.setdefault(a.crop_id, [])
        if a.reason not in out[a.crop_id]:
            out[a.crop_id].append(a.reason)
    return out


def format_rejudge_prompt_block(reasons: Sequence[str]) -> str:
    if not reasons:
        return ""
    lines = [
        "【后处理复判提示 — 请重点核对后重新输出 tags】",
        "系统在首轮打标后检测到以下异常，请据此修正，不要无视：",
    ]
    for i, r in enumerate(reasons, 1):
        lines.append(f"  {i}. {r}")
    lines.append("")
    return "\n".join(lines)


def run_tag_postprocess_pass(
    *,
    crop_metas: Sequence[Dict[str, Any]],
    tags_by_crop: Dict[str, List[str]],
    cfg: Optional[TagPostprocessConfig] = None,
    ocr_by_crop: Optional[Dict[str, Sequence[Any]]] = None,
    rejudge_fn: Optional[Callable[[str, List[str]], List[str]]] = None,
    notify: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """检测 → 自动纠偏 → 可选多轮 VLM 复判（max_rejudge_rounds）。"""
    cfg = cfg or load_tag_postprocess_config()
    log = notify or (lambda _m: None)
    if not cfg.enabled:
        return {
            "enabled": False,
            "anomalies": [],
            "auto_fixed": {},
            "rejudged": {},
            "rounds": 0,
        }

    all_anomalies: List[Dict[str, Any]] = []
    auto_fixed_all: Dict[str, List[str]] = {}
    rejudged_all: Dict[str, List[str]] = {}
    rounds_done = 0

    for round_i in range(max(1, int(cfg.max_rejudge_rounds))):
        rounds_done = round_i + 1
        anomalies = detect_tag_anomalies(
            crop_metas=crop_metas,
            tags_by_crop=tags_by_crop,
            cfg=cfg,
            ocr_by_crop=ocr_by_crop,
        )
        if not anomalies:
            break

        auto_fixed = apply_auto_fixes(tags_by_crop, anomalies)
        for cid, tags in auto_fixed.items():
            auto_fixed_all[cid] = tags
            log(f"  后处理自动纠偏 {cid} → {tags}（round {rounds_done}）")

        targets = rejudge_targets(anomalies) if cfg.rejudge else {}
        all_anomalies.extend(
            {
                "crop_id": a.crop_id,
                "rule": a.rule,
                "reason": a.reason,
                "action": a.action,
                "auto_tags": a.auto_tags,
                "round": rounds_done,
            }
            for a in anomalies
        )

        if not targets:
            break
        if rejudge_fn is None:
            log(f"  后处理待复判 {len(targets)} 裁片，无 rejudge_fn，跳过")
            break

        for cid, reasons in targets.items():
            try:
                new_tags = rejudge_fn(
                    cid, reasons if cfg.include_reason_in_prompt else []
                )
                if new_tags:
                    tags_by_crop[cid] = list(new_tags)
                    rejudged_all[cid] = list(new_tags)
                    log(f"  后处理复判 {cid} → {new_tags}（round {rounds_done}）")
            except Exception as e:
                log(f"  后处理复判失败 {cid}（round {rounds_done}）: {e}")

        again = detect_tag_anomalies(
            crop_metas=crop_metas,
            tags_by_crop=tags_by_crop,
            cfg=cfg,
            ocr_by_crop=ocr_by_crop,
        )
        leftover = apply_auto_fixes(tags_by_crop, again)
        for cid, tags in leftover.items():
            auto_fixed_all[cid] = tags
            log(f"  后处理自动纠偏 {cid} → {tags}（round {rounds_done} tail）")
        if not rejudge_targets(again):
            break

    return {
        "enabled": True,
        "anomalies": all_anomalies,
        "auto_fixed": auto_fixed_all,
        "rejudged": rejudged_all,
        "rounds": rounds_done,
    }
